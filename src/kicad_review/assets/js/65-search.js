// One search for everything: parts, nets, sheets and findings. What fits exactly comes first, then what begins with the
// words, then what holds them.

const search = {
  rows: [],                                   // the lines that are shown: {node, act}

  start(box) {
    this.input = h("input", {type: "search", placeholder: "Part, net, sheet or finding", "aria-label": "Search",
      title: "Search (/)",
      autocomplete: "off", spellcheck: "false", role: "combobox", "aria-expanded": "false", "aria-controls": "found"});
    this.list = h("div", {id: "found", class: "found", role: "listbox", hidden: true});
    box.append(this.input, this.list);
    this.input.addEventListener("input", () => this.find());
    this.input.addEventListener("focus", () => { if (this.input.value) this.find(); });
    this.input.addEventListener("keydown", e => this.key(e));
    document.addEventListener("pointerdown", e => { if (!box.contains(e.target)) this.close(); });
  },

  // [how well it fits, ...]: 0 exactly, 1 begins with it, 2 a word in it begins with it, 3 holds it; none if it does not.
  fit(text, words) {
    const t = text.toLowerCase(), i = t.indexOf(words);
    return i < 0 ? null : t === words ? 0 : i === 0 ? 1 : /[^a-z0-9]/.test(t[i - 1]) ? 2 : 3;
  },

  results(words) {
    const best = (list, texts, make) => list.map(i => {
      const fits = texts(i).map((t, k) => { const f = this.fit(t || "", words); return f === null ? 99 : f + 4 * k; });
      return [Math.min(...fits), i];
    }).filter(([f]) => f < 99).sort((a, b) => a[0] - b[0] || byRef(texts(a[1])[0], texts(b[1])[0])).map(([f, i]) =>
      ({fit: f, ...make(i)}));
    const numbers = list => list.map((x, i) => i);
    const once = new Set();                   // 130 parts with one reference are one line
    const parts = best(numbers(D.parts).filter(i => !once.has(D.parts[i].ref) && once.add(D.parts[i].ref)), i =>
      [D.parts[i].ref, D.parts[i].value, D.parts[i].fields.MPN, D.parts[i].description], i => {
      const p = D.parts[i], many = at.refs.get(p.ref);
      return {kind: "Parts", name: p.ref || "(no reference)", more: many.length > 1 ? `${many.length} parts` : p.value,
        side: p.fp < 0 ? "not on the board" : "", act: () => select({kind: "part", parts: many})};
    });
    const nets = best(numbers(D.nets).filter(i => i && !D.nets[i][3]), i => [netShort(i), netFull(i)], i => ({kind: "Nets",
      name: netShort(i), more: netFull(i) === netShort(i) ? "" : netFull(i), side: "", act: () => selectNet(i)}));
    const pages = D.sheets.length > 1 ? best(numbers(D.sheets), i => [D.sheets[i].name, D.sheets[i].path, D.sheets[i].title],
      i => ({
      kind: "Sheets", name: sheetName(i), more: D.sheets[i].title, side: "",
        act: () => toSheet(i)})) : [];
    const all = allFindings(), found = best(numbers(all), i => [all[i].title, all[i].id, all[i].group],
      i => ({kind: "Findings",
      name: all[i].title, more: all[i].id, side: "", act: () => selectFinding(all[i].id)}));
    return [parts, nets, pages, found].sort((a, b) => (a[0] ? a[0].fit : 99) - (b[0] ? b[0].fit : 99));
  },

  find() {
    const words = this.input.value.trim().toLowerCase();
    if (!words) { this.close(); return; }
    this.rows = [];
    const row = r => {
      const i = this.rows.length, node = h("div", {class: "row", role: "option", id: `found-${i}`,
        onpointerdown: e => { e.preventDefault(); this.take(i); }},
        h("b", null, r.name), h("span", null, r.more), r.side && h("i", null, r.side));
      this.rows.push({node, act: r.act});
      return node;
    };
    const kinds = this.results(words).filter(list => list.length).map(list => h("div", {role: "group",
      "aria-label": list[0].kind}, h("h4", null, list[0].kind,
      list.length > 12 && h("span", null, ` ${list.length} found, the first 12 are shown`)), list.slice(0, 12).map(row)));
    this.list.replaceChildren(...(kinds.length ? kinds : [h("p", {class: "quiet"}, "Nothing found.")]));
    this.list.hidden = false;
    this.input.setAttribute("aria-expanded", "true");
    this.mark(0);
  },

  // Only one row is marked, and the field tells a screen reader which.
  mark(i) {
    this.now = clamp(i, 0, this.rows.length - 1);
    this.rows.forEach((r, k) => r.node.setAttribute("aria-selected", k === this.now));
    const row = this.rows[this.now];
    this.input.setAttribute("aria-activedescendant", row ? row.node.id : "");
    if (row) row.node.scrollIntoView({block: "nearest"});
  },

  key(e) {
    if (e.key === "ArrowDown") this.mark(this.now + 1);
    else if (e.key === "ArrowUp") this.mark(this.now - 1);
    else if (e.key === "Enter") this.take(this.now);
    else if (e.key === "Escape") { this.close(); this.input.blur(); e.stopPropagation(); }
    else return;
    e.preventDefault();
  },

  take(i) {
    const row = this.rows[i];
    if (!row) return;
    this.close();
    this.input.blur();
    if (covers()) showList(false);
    row.act();
  },

  close() {
    this.rows = [];
    this.list.hidden = true;
    this.input.setAttribute("aria-expanded", "false");
    this.input.setAttribute("aria-activedescendant", "");
  },
};
