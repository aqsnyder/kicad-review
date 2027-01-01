// The parts list: equal parts in one line, with a search, sorting and a CSV file.

const COLUMNS = {screen: 5, paper: 2};     // so many fields have a column there
const ORDERS = /mpn|part.?(n|#)|\bp\/?n\b|^m[fp]$|manuf|mfr|supplier|vendor|lcsc|jlc|digi.?key|mouser|farnell/i;

// What the schematic says about a part besides its value and its footprint.
const fieldsOf = p => ({...p.fields, Description: p.description, Datasheet: p.datasheet});

const partsList = {
  words: "", sort: ["ref", 1], hide: true,

  start(box) {
    this.table = h("div", {class: "scroll"});
    this.count = h("span", {class: "quiet"});
    this.saving = h("div", {class: "acts"});
    const field = h("input", {type: "search", placeholder: "Filter: words of any field",
      "aria-label": "Filter the parts list",
      oninput: () => { this.words = field.value.trim().toLowerCase(); this.draw(); }});
    box.append(h("div", {class: "bar"}, field,
      h("label", null, h("input", {type: "checkbox", onchange: e => { this.hide = !e.target.checked; this.draw(); }}),
      " also what is not in the parts list"), this.count, this.saving), this.table);
    // The CSV file has every field but those for simulations. The screen and the paper have room for the first ones: those
    // that tell most parts apart, where a field that parts are ordered by counts ten times, and the long address of a data
    // sheet nothing.
    const values = new Map();
    D.parts.forEach(p => Object.entries(fieldsOf(p)).forEach(([k, v]) => {
      if (v.trim() && !/^sim\./i.test(k)) values.set(k, (values.get(k) || new Set()).add(v.trim())); }));
    const weight = k => k === "Datasheet" ? 0 : values.get(k).size * (ORDERS.test(k) ? 10 : 1);
    this.fields = [...values.keys()].sort((a, b) => weight(b) - weight(a));
    this.draw();
  },

  // The lines with these words in them. hide: without what is marked as not in the parts list. Two parts that differ in
  // any field may be two things to order, so they never share a line.
  lines(words = this.words, hide = this.hide) {
    const lines = new Map();
    D.parts.forEach((p, i) => {
      if (hide && p.nobom) return;
      const its = fieldsOf(p), line = {value: p.value.trim(), footprint: p.lib, lib: p.lib.split(":").pop(), dnp: p.dnp,
        nobom: p.nobom, fields: this.fields.map(f => Object.hasOwn(its, f) ? its[f].trim() : "")};
      const key = JSON.stringify(line);
      lines.has(key) ? lines.get(key).parts.push(i) : lines.set(key, {...line, parts: [i]});
    });
    const all = [...lines.values()];
    all.forEach(l => { l.parts.sort((a, b) => byRef(D.parts[a].ref, D.parts[b].ref));
      l.refs = [...new Set(l.parts.map(i => D.parts[i].ref || "(no reference)"))]; l.ref = l.refs[0]; });
    const [by, way] = this.sort, value = l => by === "count" ? l.parts.length : typeof by === "number" ? l.fields[by]
      : l[by];
    return all.filter(l => words.split(/\s+/).every(w => [l.value, l.footprint, ...l.refs,
      ...l.fields].join(" ").toLowerCase().includes(w)))
      .sort((a, b) => way * (by === "count" ? value(a) - value(b) : byRef(value(a), value(b))) || byRef(a.ref, b.ref));
  },

  draw() {
    const lines = this.lines(), head = (name, by) =>
      h("th", {"aria-sort": this.sort[0] !== by ? null : this.sort[1] > 0 ? "ascending" : "descending"},
      h("button", {onclick: () => { this.sort = [by, this.sort[0] === by ? -this.sort[1] : 1]; this.draw(); }}, name));
    this.count.textContent = this.summary(lines, COLUMNS.screen);
    const all = this.lines(""), saves = (text, name, lines) => h("button", {onclick: () => this.csv(name, lines)}, text);
    renew(this.saving, saves(this.words ? `Save all ${plural(all.length, "line")} as CSV` : "Save as CSV", "parts", all),
      this.words && lines.length ? saves(lines.length > 1 ? `Save only these ${lines.length}` : "Save only this one",
        "some_parts", lines) : "");
    renew(this.table, h("table", {class: "parts"},
      h("thead", null, h("tr", null, head("Count", "count"), head("References", "ref"), head("Value", "value"),
        head("Footprint", "lib"),
        this.fields.slice(0, COLUMNS.screen).map((f, i) => head(f, i)))),
      h("tbody", null, lines.map(l =>
        h("tr", {class: l.dnp && "dnp", tabindex: 0, onclick: e => { if (!e.target.closest("a")) this.show(l); },
        onkeydown: e => { if (e.key === "Enter") this.show(l); }},
      h("td", null, l.parts.length), h("td", null, l.refs.map((r, i) => [i ? ", " : "", r]), l.dnp
        ? h("span", {class: "flag"}, "not fitted") : "",
        l.nobom ? h("span", {class: "flag"}, "not in the parts list") : ""),
        h("td", null, l.value), h("td", null, loose(l.lib)),
        l.fields.slice(0, COLUMNS.screen).map(v => h("td", null, link(v))))))));
  },

  // How long a list is, and how many fields it leaves out if it has only the first `columns` of them.
  summary(lines, columns) {
    const fitted = lines.filter(l => !l.dnp).reduce((n, l) => n + l.parts.length, 0);
    const more = this.fields.length - columns;
    return `${plural(lines.length, "line")}, ${plural(fitted, "part")} fitted`
      + (more > 0 ? `, ${plural(more, "more field")} in the CSV file` : "");
  },

  show(line) { select({kind: "part", parts: line.parts}); },

  csv(name, lines) {
    const quote = v => /[",;\r\n]/.test(v) ? `"${String(v).replaceAll('"', '""')}"` : String(v);
    const safe = v => /^[=+\-@\t]/.test(v) && isNaN(v) ? `'${v}` : v;       // no formula may start in a spreadsheet
    const other = v => this.hide ? [] : [v];                                 // a column only if there can be such lines
    const rows = [["Count", "References", "Value", "Footprint", "Not fitted", ...other("Not in the parts list"),
      ...this.fields], ...lines.map(l => [l.parts.length, l.refs.join(" "), l.value, l.footprint, l.dnp ? "yes" : "",
      ...other(l.nobom ? "yes" : ""), ...l.fields])];
    save(`${fileName()}_${name}.csv`, "\ufeff" + rows.map(r => r.map(v => quote(safe(String(v)))).join(",") + "\r\n")
      .join(""), "text/csv");
  },
};
