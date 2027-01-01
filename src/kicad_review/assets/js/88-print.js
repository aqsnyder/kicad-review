// What goes on paper: the result, what was checked, what blocks, what would block but was signed off, what will be fixed and
// every note in full, one row for each kind of the other findings, and the parts list. The pictures are left out; print a
// single sheet or the board from KiCad.

function toPaper() {
  const table = (heads, rows) => h("table", null, h("thead", null, h("tr", null, heads.map(t => h("th", null, t)))),
    h("tbody", null, rows.map(r => h("tr", null, r.map(c => h("td", null, c))))));
  const section = (title, heads, rows, about) => rows.length > 0 && [h("h2", null, title), about, table(heads, rows)];

  const weight = f => isOpen(f) ? WORD[f.severity].replaceAll(" ", "\u00a0") : f.status;
  const where = f => { const p = f.places[0]; return !p ? "" : p[3] >= 0 ? `sheet ${sheetName(p[3])}`
    : `x\u00a0${mm(p[0], 2)}, y\u00a0${mm(p[1], 2)}${p[2] >= 0 ? `, ${layerName(p[2])}` : ""}`; };
  const full = (title, list) => section(`${title} (${list.length})`, ["", "Finding", "Where", "Number"],
    findings.groups(list).flatMap(g => g.list).map(f => [weight(f),
      [h("b", null, f.title), told(f), f.note && [aboutWhat(f.note) && h("p", null, `About ${aboutWhat(f.note)}`),
        h("p", null, writtenBy(f.note))]], where(f), f.id]));

  // Of the other findings the first three of each kind are named.
  const few = list => list.slice(0, 3).map(f => f.title).concat(list.length > 3 ? `and ${list.length - 3} more` : [])
    .join("; ");
  const kinds = (title, heads, groups, row) => {
    const all = groups.reduce((n, g) => n + g.list.length, 0);
    const left = groups.reduce((n, g) => n + Math.max(0, g.list.length - 3), 0);
    return section(`${title} (${all})`, heads, groups.map(g => row(g, g.list[0])), left > 0 && h("p", null,
      `${left} of them are not named here. The page has them all, and so has the record (summary.json).`));
  };

  const all = allFindings(), others = all.filter(f => !blocks(f) && !f.note);
  const would = others.filter(f => f.severity === "high"), again = others.filter(f => isOpen(f) && (f.decision || f.old));
  const rest = others.filter(f => !would.includes(f) && !again.includes(f));
  const who = d => [d.by, d.date].filter(Boolean).join(", ");
  const mind = [...D.warnings, ...D.unread, ...D.notes.messages];
  const open = findings.groups(rest.filter(isOpen), f => [f.severity]);
  const done = findings.groups(rest.filter(f => !isOpen(f)), ({decision: d}) => [d.by, d.date, d.reason]);
  const lines = D.parts.length ? partsList.lines("", true) : [];              // whatever is typed in the tab

  $("#paper").replaceChildren(h("div", null,
    h("h1", null, `Review of ${fullName()}`), D.title && D.title !== D.name && h("p", null, D.title),
    h("p", null, D.files.map(f => `${f.file} (sha256 ${f.sha256.slice(0, 12)})`).join(", "),
      D.git && `, commit ${commitWords()}`),
    h("p", null, `Made ${when(D.made)} with kicad-review ${D.tool}${D.kicad ? ` and KiCad ${D.kicad}` : ""}, `
      + `printed ${when(new Date().toISOString())}.`),
    h("h2", null, verdictWords()), signedWords(),
    table(["Checked", "", ""], standings().map(({what, words, text}) => [what, words, text])),
    section("Keep in mind", [""], mind.map(text => [text])),
    full("What blocks the release", all.filter(blocks)),
    section(`Would block, but was signed off (${would.length})`, ["Finding", "Where", "By", "Why", "Number"],
      findings.groups(would).flatMap(g => g.list).map(f => [f.title, where(f), who(f.decision), f.decision.reason, f.id])),
    full("To be fixed, or to be decided again", again),
    full("Notes", all.filter(f => f.note && !blocks(f))),
    kinds("What else was found", ["", "Count", "Kind", "Which"], open,
      (g, f) => [weight(f), g.list.length, g.name, few(g.list)]),
    kinds("Signed off", ["Count", "Which", "By", "Why"], done, (g, {decision: d}) =>
      [g.list.length, few(g.list), who(d), d.reason]),
    lines.length > 0 && section("Parts", ["Count", "References", "Value", "Footprint",
      ...partsList.fields.slice(0, COLUMNS.paper)], lines.map(l => [l.parts.length, l.refs.join(", ")
        + (l.dnp ? " (not fitted)" : ""), l.value, l.lib, ...l.fields.slice(0, COLUMNS.paper)]),
      h("p", null, partsList.summary(lines, COLUMNS.paper)))));
  const texts = $$("#paper *").flatMap(node => [...node.childNodes]).filter(node => node.nodeType === Node.TEXT_NODE);
  texts.forEach(node => node.replaceWith(...loose(node.data)));
}
