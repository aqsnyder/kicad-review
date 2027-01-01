// The notes file in the browser: the same format, by the same list of keys, as in notes.py.

function writeToml({now, seen}) {
  const text = v => JSON.stringify(clean(String(v)));
  const isDate = v => /^\d{4}-\d\d-\d\d$/.test(v) && !isNaN(Date.parse(v)) && new Date(v).toISOString().startsWith(v);
  const value = (k, v) => Array.isArray(v) ? `[${v.map(text).join(", ")}]` : typeof v === "number" ? String(v)
    : k === "date" && isDate(v) ? v : text(v);
  const table = (name, pairs) => [name, ...pairs.filter(([, v]) => v !== undefined && v !== null && v !== "")
    .map(([k, v]) => `${/^[\w-]+$/.test(k) ? k : text(k)} = ${value(k, v)}`), ""];
  const out = [`# Review notes for ${D.name}. kicad-review reads this file beside the board.`, "format = 1", ""];
  const file = ownFile();
  if (file) out.push(...table("[board]", [["file", file.file], ["sha256", file.sha256]]));
  if (idsOf(now, "check").length) out.push(...table("[check]", idsOf(now, "check")));
  const places = new Map(D.notes.order.map((id, i) => [id, i])), place = ([id]) => places.get(id) ?? 1e9;
  for (const [, note] of idsOf(now, "note").sort((a, b) => place(a) - place(b)))        // or git shows each one that moves
    out.push(...table("[[note]]", Object.entries(note)));
  const groups = new Map();                 // what was decided at one time for one reason is one block
  for (const [id, {said, ...d}] of decided({now, seen})) {
    const group = JSON.stringify([d, !said]);
    if (!groups.has(group)) groups.set(group, {d, all: []});
    groups.get(group).all.push([id, said]);
  }
  for (const {d, all} of groups.values()) {
    const said = all[0][1];                 // else somebody wrote them as a list, without what they said
    out.push(...table("[[decision]]", [["findings", said ? "" : all.map(x => x[0])], ...Object.entries(d)]));
    if (said) out.push(...table("[decision.findings]", all));
  }
  return [...out, "# For the page: a number for each version that the notes and decisions ever had. By them it knows which",
    "# of two files has the newer one. Of each note and decision the number of the version above is the last one.",
    "[versions]", "seen = [", ...inOrder({now, seen}).map(id => `  ${text(id)},`), "]", ""].join("\n");
}

// The text of a file. In another encoding its letters would be lost, and notes.py does not read it either.
async function textOf(file) {
  const bytes = await file.arrayBuffer();
  try { return new TextDecoder("utf-8", {fatal: true}).decode(bytes); }
  catch { throw new Error("it is not saved as UTF-8. Save it as UTF-8 in your editor"); }
}

const ownFile = () => D.files.find(f => f.what === "board") || D.files[0];

// The state that a notes file with this name holds. An error that says what is wrong with it, if there is something: a file
// is taken as a whole or not at all.
async function readNotes(source, name) {
  const root = clean(readToml(source)), wrong = [], keys = D.notes.keys;
  const need = (yes, text) => { if (!yes) wrong.push(text); };
  if (root.finding) throw new Error("it is a file of kicad-review 0.1. Put it beside the board and build the page again");
  need(root.format === undefined || root.format === 1, `format ${root.format} is not known`);
  for (const k of Object.keys(root)) need(k === "format" || Object.hasOwn(keys, k), `${k} is not known`);

  const text = v => typeof v === "string", texts = v => Array.isArray(v) && v.every(text);
  const kinds = {
    text: [text, "a text in quotes"], texts: [texts, 'a list of texts, as in ["U1", "U2"]'],
    number: [v => typeof v === "number" && Math.abs(v) < 1e6, "a number, as in 12.5"],
    date: [text, "a date, as in 2026-12-31"],
    findings: [v => typeof v === "object" && texts(Object.values(v)), "a list of ids, or a table of ids and texts"],
  };
  // The keys of a table that are right, with the words in their own spelling ("High" is "high").
  const table = (name, from, where) => {
    const out = {};
    for (const [k, v] of Object.entries(Object(from))) {
      const kind = Object.hasOwn(keys[name], k) ? keys[name][k] : null, word = text(v) ? v.trim().toLowerCase() : "";
      if (!kind) need(false, `${where}: ${k} is not known`);
      else if (text(kind)) {
        need(kinds[kind][0](v), `${where}: ${k} must be ${k === "need" ? 'a list, as in ["drc", "erc"]' : kinds[kind][1]}`);
        out[k] = v;
      }
      else if (Object.hasOwn(kind, word)) out[k] = kind[word];
      else need(false, `${where}: ${k} ${JSON.stringify(v)} is not known, use `
        + [...new Set(Object.values(kind))].join(" or "));
    }
    return out;
  };
  const all = name => [root[name] || []].flat().map((from, i) => {
    const where = `${name} ${i + 1}${text(from.title) ? ` (“${from.title.slice(0, 60)}”)` : ""}`;
    return [table(name, from, where), where];
  });
  const [check, board, versions] = ["check", "board", "versions"].map(name => table(name, root[name], `[${name}]`));
  const list = all("note"), decisions = all("decision");
  if (wrong.length) throw new Error(few(wrong));
  if (check.need) check.need = check.need.map(word => word.trim().toLowerCase());
  for (const word of check.need || []) need(D.notes.needs.includes(word), `[check]: need ${JSON.stringify(word)} is not `
    + `known, use ${D.notes.needs.join(" or ")}`);
  need(!(check.capacitor_distance <= 0), "[check]: capacitor_distance must be more than 0");
  // What somebody accepted on another board must not let this one pass. A file without [board] goes by its name:
  // motor.review.toml is for motor, and motor.review (1).toml, as a browser calls the second one, too.
  const called = file => file.split(/[\\/]/).at(-1).replace(/\.[^.]*$/, "").toLowerCase(), {file: here} = ownFile() || {};
  const [, named] = name.match(/^(.+)\.review(?: ?\(\d+\)|-\d+)?\.toml$/i) || [];
  const its = board.file || named && here && named + here.slice(here.lastIndexOf("."));
  if (its && here && called(its) !== called(here)) {
    throw new Error(`it was written for ${its}, and this is ${here}. If its notes and decisions are right for this board `
      + `too, write file = "${here}" into its table [board]`);
  }

  const ids = new Set(), decided = new Set();
  for (const [n, where] of list) {
    need(visible(n.title), `${where} has no title`);
    need(n.severity, `${where} has no severity: high, medium or low`);
    need((n.x === undefined) === (n.y === undefined), `${where} has only one of x and y`);
    need(!n.id || !ids.has(n.id), `two notes have the id ${n.id}`);
    need(!notes.tools.some(f => f.id === n.id), `a note cannot have the id of a finding (${n.id}): give it another one`);
    ids.add(n.id);
  }
  for (const [d, where] of decisions) {
    const its = Array.isArray(d.findings) ? d.findings : Object.keys(d.findings || {});
    need(its.length, `${where} names no findings`);
    need(d.decision, `${where} does not say whether to accept or to fix`);
    need(d.decision !== "accept" || visible(d.reason) && visible(d.by),
      `${where} accepts without a reason or without a name`);
    for (const id of its) { need(!decided.has(id), `${id} is decided more than once`); decided.add(id); }
  }
  if (wrong.length) throw new Error(few(wrong));
  for (const [n] of list) for (let i = 0; !n.id; i++) {           // without an id: one that is made from the title
    const id = await idOf(`${n.title}${i || ""}`);
    if (!ids.has(id)) { n.id = id; ids.add(id); }
  }
  for (const [n] of list) {                 // too long a title is cut, as notes.py does it
    const all = n.title, title = [...all].slice(0, LONG).join("");
    if (title === all) continue;
    Object.assign(n, {title, text: n.text ? `${all}\n\n${n.text}` : all});
    for (const [d] of decisions) if (!Array.isArray(d.findings) && d.findings[n.id] === all) d.findings[n.id] = title;
  }
  const some = list.map(([n]) => ({status: "open", ...n}));
  return {...stateFrom(some, decisions.map(([d]) => d), check, versions.seen), versions: Boolean(root.versions)};
}

const few = wrong => wrong.slice(0, 3).join("; ") + (wrong.length > 3 ? `; and ${wrong.length - 3} more` : "");

async function idOf(text) {
  if (!crypto.subtle) throw new Error("a note in it has no id, and a page from a server without https cannot make one. Write "
    + 'one into the file, as in id = "N-1", or open the page as a file');
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return "N-" + [...new Uint8Array(hash)].slice(0, 3).map(b => b.toString(16).padStart(2, "0")).join("");
}

// Reads the part of TOML that a notes file uses: tables, lists of tables, texts, numbers, dates, yes and no, lists.
function readToml(source) {
  source = source.replace(/^\ufeff/, "").replaceAll("\r\n", "\n");
  const root = Object.create(null);         // no name in a file can mean something else than what stands there
  let here = root, i = 0;
  const fail = what => { throw new Error(`line ${source.slice(0, i).split("\n").length}: ${what}`); };
  if (source.includes("\r")) fail("the lines end in an old way (CR alone). Save the file with other line ends");
  const match = pattern => {                // what stands here, if the pattern fits
    pattern.lastIndex = i;
    const found = pattern.exec(source);
    if (found) i += found[0].length;
    return found && found[0];
  };
  const blank = (lines = false) => {
    for (;;) {
      if (/[ \t]/.test(source[i] || "") || lines && source[i] === "\n") i++;
      else if (source[i] === "#") while (i < source.length && source[i] !== "\n") i++;
      else return;
    }
  };
  const string = () => {
    const quote = source[i], long = source.startsWith(quote.repeat(3), i), end = long ? quote.repeat(3) : quote;
    let out = "";
    i += end.length;
    if (long && source[i] === "\n") i++;
    while (!source.startsWith(end, i)) {
      if (i >= source.length || !long && source[i] === "\n") fail("a text has no end");
      if (quote === '"' && source[i] === "\\") {
        const c = source[++i], simple = {b: "\b", t: "\t", n: "\n", f: "\f", r: "\r", e: "\u001b", '"': '"', "\\": "\\"}[c];
        if (simple !== undefined) { out += simple; i++; }
        else if (c === "u" || c === "U") {
          const n = c === "u" ? 4 : 8, code = source.slice(i + 1, i + 1 + n);
          if (!/^[0-9a-f]+$/i.test(code) || code.length < n || parseInt(code, 16) > 0x10ffff) fail("an unknown letter code");
          out += String.fromCodePoint(parseInt(code, 16));
          i += n + 1;
        } else if (long && /\s/.test(c)) while (/\s/.test(source[i] || "")) i++;
        else fail("an unknown sign after a backslash");
      } else out += source[i++];
    }
    i += end.length;
    if (long) while (source[i] === quote) { out += quote; i++; }
    return out;
  };
  // What stands between two brackets, one after the other with commas between them.
  const several = (end, read) => {
    i++;
    for (;;) {
      blank(true);
      if (source[i] === end) { i++; return; }
      read();
      blank(true);
      if (source[i] === ",") i++;
      else if (source[i] !== end) fail(`a comma or ${end} is missing`);
    }
  };
  const pair = into => {
    const key = name();
    blank();
    if (source[i++] !== "=") fail(`= is missing after ${key}`);
    blank();
    if (key in into) fail(`${key} is there twice`);
    into[key] = value();
  };
  const value = () => {
    if (source[i] === '"' || source[i] === "'") return string();
    if (source[i] === "[") { const list = []; several("]", () => list.push(value())); return list; }
    if (source[i] === "{") { const table = Object.create(null); several("}", () => pair(table)); return table; }
    const date = match(/\d{4}-\d\d-\d\d(?:[t ]\d\d:[\d:.]+(?:z|[+-]\d\d:\d\d)?)?(?![^\s,\]}#])/yi);
    if (date) return date.slice(0, 10);     // without the time, as in notes.py
    const word = match(/[^\s,\]}#]+/y) || fail("a value is missing");
    if (word === "true" || word === "false") return word === "true";
    const number = Number(word.replaceAll("_", ""));
    if (!isFinite(number)) fail(`${word} is no value (texts stand in quotes)`);
    return number;
  };
  const name = () => source[i] === '"' || source[i] === "'" ? string() : match(/[\w-]+/y) || fail("a name is missing");
  for (;;) {
    blank(true);
    if (i >= source.length) return root;
    if (source[i] === "[") {
      const many = source[i + 1] === "[";
      i += many ? 2 : 1;
      blank();
      let key = name(), top = root;
      blank();
      if (source[i] === "." && root[key]) {                                     // a table in the last one of that name
        i++;
        blank();
        top = [root[key]].flat().at(-1);
        key = name();
        blank();
      }
      if (!source.startsWith(many ? "]]" : "]", i)) fail("a ] is missing");
      i += many ? 2 : 1;
      if (key in top && !(many && Array.isArray(top[key]))) fail(`[${key}] is there twice`);
      here = Object.create(null);
      if (many) (top[key] ||= []).push(here); else top[key] = here;
    } else pair(here);
    blank();
    if (i < source.length && source[i] !== "\n") fail("there is more than one value in a line");
  }
}
