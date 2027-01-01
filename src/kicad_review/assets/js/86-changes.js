// What has changed since another version of the design, group by group, as diff.py found it. Rows of the kind "note" say
// what there is to know about the other version, and are no changes.

const changes = {
  start(box) {
    const {since} = D.changes, sign = {added: "+", removed: "−", changed: "•"};
    const [notes, rows] = [D.changes.rows.filter(r => r[1] === "note"), D.changes.rows.filter(r => r[1] !== "note")];
    const found = some => some.some(r => r[4].length || r[5].length || r[6].length);
    const show = (title, some) => select({kind: "place", title, back: "changes", pins: [],
      parts: [...new Set(some.flatMap(r => r[5]))],
      nets: [...new Set(some.flatMap(r => r[6]))], places: some.flatMap(r => r[4])});
    box.append(h("div", {class: "changes"}, h("h2", null, `Changed since ${since}`),
      notes.map(r => h("p", null, r[2])),
      h("p", null, rows.length ? "Lengths are in mm, angles in degrees."
        : notes.length ? "No change was found." : "Nothing has changed."),
      [...new Set(rows.map(r => r[0]))].map(group => {
        const some = rows.filter(r => r[0] === group);
        return h("section", null, h("h3", null, group, h("span", {class: "count"}, some.length),
          some.length > 1 && found(some) && h("button", {onclick: () => show(group, some)}, "Show all")),
        h("table", {class: "numbers"}, h("tbody", null,
          some.map(r => h("tr", null, h("td", {class: `sign ${r[1]}`, title: r[1]}, sign[r[1]]),
          h("td", null, h("b", null, r[2]), r[3].map(line => h("div", null, line))),
          h("td", null, found([r]) && h("button", {onclick: () => show(r[2], [r])}, "Show")))))));
      })));
  },
};
