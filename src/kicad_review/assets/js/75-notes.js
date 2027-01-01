// Notes that people write, and what they decide about findings.
//
// They live in the notes file <board>.review.toml. The browser cannot write into the project, so it keeps every change in
// its own storage at once, says how many are not in the file yet, and saves the file when asked.
//
// The same notes can change in several places: in a newer notes file, in another window, in the file of a colleague. So one
// state never takes the place of another, they are joined. Every version of a note or a decision has an id, and a state has
// the ids of all versions that it knows of, also of what was deleted. So of two versions the newer one is that of the side
// that knows the other one. If neither does, or if both do, both have changed the same thing: one of the two is used and the
// other one is put aside, for somebody to choose. Nothing is dropped without a word.
//
// A version is what it says and not who says it, so what two people say in the same words is one version. And what a page
// was built with is only as good as its notes file: if the next page comes without it, it is gone. Only what somebody has
// said in this browser, or has loaded here, is kept until it stands in a notes file.
//
// A state is {now, seen}. now: a Map with all that a notes file holds, "note N-1" -> the note, "decision DRC-clearance-1" ->
// {decision, reason, by, date, said}, "check need" -> ["drc", "erc"]. seen: a Map, "note N-1" -> the Set of its ids.

const noteOf = id => `note ${id}`, decisionOf = id => `decision ${id}`;
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const keysOf = (...maps) => [...new Set(maps.flatMap(x => [...x.keys()]))];
const put = (now, key, value) => value ? now.set(key, value) : now.delete(key);
const byKicad = f => !!f.decision && f.decision.by === "excluded in KiCad";
const idsOf = (now, kind) => [...now].filter(([key]) => key.startsWith(`${kind} `))         // [[id, its value], ...]
  .map(([key, value]) => [key.slice(kind.length + 1), value]);
// What was decided about a note that is deleted now. Nobody needs to see that, or to choose there.
const isIdle = (state, key) => key.startsWith("decision ") && isGone(look(state, noteOf(key.slice(9))).id)
  && !notes.tools.some(f => f.id === key.slice(9));
const decided = state => idsOf(state.now, "decision").filter(([id]) => !isIdle(state, decisionOf(id)));
// How many things these versions are about: one of them may have several.
const counted = some => plural(new Set(some.map(a => a.key)).size, "note or decision", "notes or decisions");
const LONG = 200;                           // letters of a title, as in notes.py
const today = () => { const t = new Date(); return new Date(t - t.getTimezoneOffset() * 60000).toISOString().slice(0, 10); };

// A note with its keys in the order of the notes file and without the empty ones, so that equal notes are equal texts.
const tidy = note => Object.fromEntries(Object.keys(D.notes.keys.note)
  .filter(k => ![undefined, null, ""].includes(note[k]) && !(Array.isArray(note[k]) && !note[k].length))
  .map(k => [k, note[k]]));

// Signs that nobody sees, and halves of letters. They come with a text that was copied out of a PDF file. page.py writes
// none of them into a page, so a note with one of them would say something else there.
const HIDDEN = new RegExp("[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f-\\x9f\\u202a-\\u202e\\u2066-\\u2069]"
  + "|[\\ud800-\\udbff](?![\\udc00-\\udfff])|(?<![\\ud800-\\udbff])[\\udc00-\\udfff]", "g");
const visible = text => /[^\p{C}\p{Z}]/u.test(text || "");           // is there anything to be seen? As _empty in notes.py
const typed = text => visible(text) ? text.replace(HIDDEN, " ").trim() : "";
const clean = x => typeof x === "string" ? x.replace(HIDDEN, "\ufffd") : Array.isArray(x) ? x.map(clean)
  : x && typeof x === "object" ? Object.fromEntries(Object.entries(x).map(pair => pair.map(clean))) : x;

// What an acceptance is about: for a note its title, for a finding of a tool the numbers in it, without those of names such
// as U5, and its nets, without the numbers of the parts that KiCad has named some after ("Net-(D1-K)"). If that is another
// one now, the finding is open again. findings.py has the same rule: _still_says.
const numbers = title => (title.match(/(?<![\w.])\d(?:[\w.]*\w)?/g) || []).sort().join(" ");
const bare = text => text.replace(/(Net|unconnected)-\(\S*\)/g, "$1-()");
const named = (title, net) => [D.nets[net][1], netFull(net)].some(name =>
  new RegExp(`(?<![^\\s(])${bare(name).replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![^\\s:;,.)])`).test(bare(title)));
const stillSays = (f, said) => said === f.title || f.source !== "note" && numbers(said) === numbers(f.title)
  && f.nets.every(net => !named(f.title, net) || named(said, net));

// ---- versions
// The id of a version: what it is about, and a number that is made from what it says, "note N-1 5e3f2a11". So it is the same
// in every browser. n: how often the same has been said before. A note that is fixed and then opened again is not in its
// first version, although it says the same.
function version(key, value, n = 0) {
  const plain = typeof value === "object" && !Array.isArray(value) ? Object.entries(value).sort() : value;
  return `${key} ${hashOf(JSON.stringify([n, plain]))}`;
}

const keyOf = id => id.slice(0, id.lastIndexOf(" ")), numberOf = id => id.slice(id.lastIndexOf(" ") + 1);

// A deletion says nothing. So its number is made from the version that was deleted, and the deletions are counted: the first
// one is "note N-1 -001e2b4c5d9".
const isGone = id => numberOf(id).startsWith("-");
const countOf = id => parseInt(numberOf(id).slice(1, -8), 16) || 0;              // which deletion it is, 0 for an odd one
const lastGone = ids => ids.filter(isGone).sort((a, b) => countOf(a) - countOf(b) || (a < b ? -1 : 1)).at(-1) || "";

// Are these the ids of somebody who knows this version? It has one id, but if two people have each deleted a version of it,
// both deletions count.
function isKnown(ids, {id, ids: its}) {
  const gone = isGone(id) ? its.filter(isGone) : [];
  const own = gone.length > countOf(id) ? gone : [id];
  return own.every(one => ids.includes ? ids.includes(one) : ids.has(one));
}

function hashOf(text) {                     // FNV-1a, 32 bits
  let hash = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) hash = Math.imul(hash ^ text.charCodeAt(i), 0x01000193);
  return (hash >>> 0).toString(16).padStart(8, "0");
}

const idsIn = seen => [...seen.values()].flatMap(ids => [...ids]);

function learn({seen}, ids) {
  for (const id of ids) seen.set(keyOf(id), (seen.get(keyOf(id)) || new Set()).add(id));
}

// What a state says about something, null if nothing, the id of this version, and the ids of all that it knows of it.
// Without an id it was never there.
function look({now, seen}, key) {
  const value = now.get(key) || null, ids = [...seen.get(key) || []];
  let id = value ? "" : lastGone(ids);
  for (let n = 0, next; value && ids.includes(next = version(key, value, n)); n++) id = next;
  return {key, value, id, ids};
}

// All ids of a state for a file or another page: of each thing, the one in use is the last. The sign-off of a deleted note
// stands in neither. So its ids do not either, or it would be one that somebody has taken out.
const inOrder = ({now, seen}) => [...seen.keys()].sort().flatMap(key => {
  const {value, id, ids} = look({now, seen}, key);
  return value && isIdle({now, seen}, key) ? [] : [...ids.filter(one => one !== id).sort(), id];
});

// The next version, on top of this one: somebody says this now, or says it again, or deletes it (null).
function next({key, id, ids}, value) {
  let n = value ? 0 : Math.max(ids.filter(isGone).length, countOf(lastGone(ids))) + 1;
  while (value && ids.includes(version(key, value, n))) n++;
  const own = value ? version(key, value, n) : `${key} -${n.toString(16).padStart(3, "0")}${hashOf(id)}`;
  return {key, value, id: own, ids: [...ids, own]};
}

// The state with these entries and ids. What was written by hand has no id yet, and what was taken out by hand is deleted.
// file: are they from a notes file? There the id in use is the last one of its thing. If it is another one now, somebody has
// set that back by hand, and says it again.
function asState(now, ids = [], file = false) {
  const state = {now: new Map(now), seen: new Map(), known: new Set(), aside: [], undone: []};
  learn(state, ids);
  for (const key of keysOf(state.now, state.seen)) {
    const its = look(state, key), last = its.ids.at(-1);
    if (!its.id || file && its.id !== last) learn(state, next({...its, id: last}, its.value).ids);
  }
  return state;
}

// Makes a state as if it had never heard of these versions, but for those that its page came with. back: what it says
// instead of them.
function forget(state, some, back) {
  const ids = new Set(some.filter(id => !state.known.has(id)));
  for (const key of keysOf(state.now, state.seen)) if (ids.has(look(state, key).id)) put(state.now, key, back(key));
  for (const id of ids) state.seen.get(keyOf(id))?.delete(id);
  for (const key of [...ids].map(keyOf)) if (!state.now.has(key) && !look(state, key).id) state.seen.delete(key);
  state.aside = state.aside.filter(a => !ids.has(a.id));
}

function stateFrom(list, decisions, check, seen) {
  const now = [...Object.entries(check).filter(([, v]) => v).map(([k, v]) => [`check ${k}`, v]),
    ...list.map(n => [noteOf(n.id), tidy(n)])];
  for (const {findings: some, decision, reason = "", by = "", date = ""} of decisions) {
    const all = Array.isArray(some) ? some.map(id => [id, ""]) : Object.entries(some);
    for (const [id, said] of all) now.push([decisionOf(id), {decision, reason, by, date, said}]);
  }
  return asState(now, seen, true);
}

// Two versions of the same thing: does the second one say the "same", is it "newer" or "older", or have "both" changed it?
function compare(mine, its) {
  if (same(mine.value, its.value)) return "same";
  const known = isKnown(its.ids, mine), knows = isKnown(mine.ids, its);
  if (known !== knows) return known ? "newer" : "older";
  return !mine.id ? "newer" : !its.id ? "older" : "both";                       // one side has never heard of it
}

const among = (list, a) => list.some(b => b.key === a.key && (b.id === a.id || !a.value && !b.value));

// Those of these versions that are still a question. One is none any more if what is used says the same or knows it, or if
// another one of them knows it. But what was in use in this browser stays one, whatever the makers of a file have known.
function openOnes(list, state) {
  const all = [], ours = a => ["this browser", "another window"].includes(a.from);
  for (const a of list) {
    const mine = look(state, a.key);
    // Where a thing has never been, a colleague who has deleted it is not answered yet.
    if (same(a.value, mine.value) && (mine.id || ours(a))) learn(state, a.ids);
    const old = all.find(b => among([a], b));
    if (!old) { all.push({...a}); continue; }
    old.ids = [...new Set([...old.ids, ...a.ids])];
    if (!old.value) old.id = lastGone(old.ids);
  }
  return all.filter(a => !isKnown(look(state, a.key).ids, a)
    && !all.some(b => b.key === a.key && isKnown(b.ids, a) && !isKnown(a.ids, b) && (ours(b) || !ours(a))));
}

const notes = {
  list: [],                                 // all findings as they stand now
  came: null,                               // a Map like `now`: what the page came with, from its notes file or by savePage
  newest: "",                               // the newest page whose notes are in here: this one, or one that was built later
  now: null, seen: null,                    // the state here
  known: null,                              // the ids that came with a page. All others were made or loaded in this browser
  own: [],                                  // the versions that this page came with, also if a newer one counts now
  saved: null,                              // what was last saved from here
  aside: [],                                // [{key, value, id, ids, from}]: what is not used, until somebody chooses
  before: [],                               // in the same form: what was used until somebody chose another one
  undone: [],                               // [{at, ids}]: files that were loaded and then undone, for the other windows
  news: null,                               // what to tell at the start

  start() {
    const written = D.findings.filter(f => f.source === "note");
    this.key = `notes:${D.key}`;
    this.newest = D.made;
    this.tools = D.findings.filter(f => f.source !== "note");
    this.made = new Map(written.map(f => [f.id, f]));
    const {now, seen} = D.notes.now ? asState(D.notes.now, D.notes.seen)
      : stateFrom(written.map(f => f.note), D.notes.decisions, D.notes.check, D.notes.seen);
    Object.assign(this, {came: now, now: new Map(now), seen, known: new Set(idsIn(seen)),
      own: keysOf(now, seen).map(key => look({now, seen}, key))});
    this.restore();
    const {made, ids} = this.last(), own = this.own.map(a => a.id);
    if (D.made > made && (ids.length || own.length)) store.write(`last:${this.key}`, {made: D.made, ids: own});
    this.rebuild();
    on("note", what => writeNote(null, what));
    addEventListener("beforeunload", e => { if (this.touched && this.unsaved()) e.preventDefault(); });
    addEventListener("storage", e => { if (e.key === "kicad-review:" + this.key) this.listen(); });
  },

  // Is a note in the page itself? One that was written here is not in the page that others have.
  inPage(id) { return this.made.has(id) || (D.notes.now || []).some(([key]) => key === noteOf(id)); },

  // ---- changes
  set(key, value) { this.use(next(look(this, key), value)); },

  use({key, value, ids}) {                  // this version, from now on
    learn(this, ids);
    put(this.now, key, value);
  },

  // What somebody has written in a form. was: what stood there when it was opened. Another window may have changed that
  // meanwhile, and then it is put aside.
  replace(key, value, was) {
    const mine = look(this, key);
    if (same(mine.value, value)) return;
    this.set(key, value);
    if (!mine.value || same(mine.value, was)) return;
    this.seen.get(key).delete(mine.id);
    this.aside.push({...mine, from: "another window"});
  },

  // Does what somebody wants, on top of what other windows have written meanwhile. Returns what the next message must say
  // too, because it takes the place of the one here.
  change(action) {
    this.touched = true;
    this.hear();
    action();
    this.aside = openOnes(this.aside, this);
    const warning = this.write() || this.warned ? ""
      : " This browser does not keep notes. Save the notes file before you close the page.";
    if (warning) { this.warned = true; toast(warning.trim()); }
    this.rebuild();
    emit("findings");
    return warning;
  },

  // ---- joining
  // Takes over what is newer in another state, and puts aside what both have changed. Returns what was taken, and what is a
  // new question. from: what to call the other state. file: is it a file that somebody has sent? Then a person must say
  // yes to what is taken away in it. whole: does all of the other state count, or only what was changed in the browser?
  // (What else a page has is from its own notes file.) stays: is a question here still one if the other state uses what it
  // is about? theirs: is the other version used where both have changed something?
  join(there, from, {file = false, whole = true, stays = file, theirs = () => false} = {}) {
    const taken = [], asked = this.aside, questions = [...asked, ...there.aside];
    for (const key of keysOf(this.now, there.now, there.seen)) {
      const mine = look(this, key), its = look(there, key);
      if (file && !its.value && isIdle(there, key)) continue;                   // the question is about the note itself
      const own = its.ids.filter(id => !there.known.has(id));                   // what was said in the browser
      const open = () => stays && asked.some(a => a.key === key && isKnown(a.ids, its));
      let word = compare(mine, its);
      if (!whole && isKnown(there.known, its)) {        // what came with that page does not count here
        if (mine.value || lastGone(own)) learn(this, own);                      // what it has replaced must not come back
        continue;
      }
      // The notes file knows what was said in the browser, so it is later. Or that was changed, and changed back before
      // anybody else has seen it, which is as good as no change.
      if (!whole && word === "both" && !open() && (isKnown(mine.ids, its)
        || same(its.value, there.came.get(key) || null) && !own.some(id => mine.ids.includes(id)))) word = "older";
      if (word === "newer" && (file && !its.value || open())) word = "both";
      if (word === "newer") { this.use(its); taken.push(its); }
      if (word !== "both") { if (!open()) learn(this, its.ids); continue; }     // what a question knows stays with it
      const use = theirs(its, mine), [kept, other] = use ? [its, mine] : [mine, its];
      if (use) { put(this.now, key, its.value); this.seen.set(key, new Set(its.ids)); }
      if (use && isKnown(this.known, mine)) continue;                           // that is only what the page came with
      // If each side knows what the other one says, the question is as if the other one had said it again.
      const all = {...kept, ids: [...new Set([...kept.ids, ...other.ids])]};
      questions.push({...isKnown(kept.ids, other) ? next(all, other.value) : other, from});
    }
    this.aside = openOnes(questions, this);
    const isNew = a => !asked.some(b => b.key === a.key && same(b.value, a.value)) && !isIdle(this, a.key);
    return [taken.filter(a => !isIdle(this, a.key)), this.aside.filter(isNew)];
  },

  // What was put aside and still is something else than what is used.
  others() {
    return [...this.aside, ...this.before]
      .filter(a => !same(a.value || undefined, this.now.get(a.key)) && !isIdle(this, a.key))
      .sort((a, b) => a.key < b.key ? -1 : +(a.key > b.key));
  },

  // The version that was put aside is used, and the one that was used is put aside.
  choose(a) {
    const mine = look(this, a.key), is = b => b.key === a.key && [a, mine].some(x => same(x.value, b.value));
    if (same(mine.value, a.value)) return;  // another window was quicker
    this.before = [...this.before.filter(b => !is(b)), {...(mine.id ? mine : next(mine, null)), from: "before"}];
    if (isKnown(mine.ids, a)) this.set(a.key, a.value); else this.use(a);
  },

  // What is used stays, by the word of somebody who knows the others: those that were shown. What has come since stays too.
  settle(shown) {
    const late = this.others().filter(a => !among(shown, a)), some = this.aside.filter(a => !late.includes(a));
    learn(this, some.flatMap(a => a.ids));
    for (const key of new Set(some.map(a => a.key))) this.set(key, this.now.get(key) || null);           // said again
    const rest = list => list.filter(a => late.includes(a));
    Object.assign(this, {aside: rest(this.aside), before: rest(this.before)});
  },

  // The page that was built last of all that have been open in this browser, and the versions that it came with.
  last() {
    const last = store.read(`last:${this.key}`);
    return last && Array.isArray(last.ids) && last.ids.every(id => typeof id === "string") ? last : {made: "", ids: []};
  },

  // What to say if this page does not show all of its own notes file. Of two pages the one that was built later counts, but
  // a server may have built that one with an older file. Or if it does not show all of the file of a later page: it does not
  // hear of that one before somebody has changed something there.
  hidden() {
    const {made, ids} = this.last(), has = new Set(idsIn(this.seen));
    const lacks = made > this.newest ? ids.filter(id => !has.has(id)).map(id => ({key: keyOf(id)})) : [];
    if (lacks.length) return `A page that was built later (${when(made)}) has been open in this browser. ${counted(lacks)} `
      + `of its notes file ${lacks.length > 1 ? "are" : "is"} not in this one, and would be missing in a file that is saved `
      + "here. Save the notes file in that page, or load it here first.";
    const some = this.newest === D.made ? [] : this.own.filter(a => !isKnown(this.seen.get(a.key) || [], a));
    return some.length ? `A page that was built later (${when(this.newest)}) has been open in this browser, so this one `
      + `shows the notes of that page. ${counted(some)} of its own notes file ${some.length > 1 ? "are" : "is"} not among `
      + "them. If this file is the newer one, load it." : "";
  },

  // ---- the browser's storage: {stamp: another one each time, and newest to undone}
  stored() {
    try {
      const old = store.read(this.key), came = new Map(old.came), state = asState(old.now, old.seen);
      const [aside, before, undone] = [old.aside, old.before, old.undone].map(list => [...list || []]);
      for (const a of [...aside, ...before, ...undone]) a.ids.forEach(keyOf);   // an error if it is odd
      return {...old, ...state, came, aside, before, undone, known: new Set(old.known),
        saved: old.saved && new Map(old.saved)};
    } catch { return null; }                // nothing there, or nothing of ours
  },

  write() {
    const stamp = newId(), {newest, came, now, seen, known, saved, aside, before, undone} = this;
    const done = store.write(this.key, {stamp, newest, came: [...came], now: [...now], seen: idsIn(seen),
      known: [...known], saved: saved && [...saved], aside, before, undone});
    if (done) this.stamp = stamp;           // else what is there is older than what is here
    return done;
  },

  // What an earlier visit left in this browser.
  restore() {
    const old = this.stored(), isNew = old && !(old.newest >= this.newest);
    if (!old) return;
    const n = this.hear("this browser").length, open = this.others().filter(a => this.aside.includes(a));
    const mine = open.filter(a => a.from === "this browser");
    if (isNew && (n || open.length)) {      // the page was built anew
      this.news = [[n && `${plural(n, "change")} from this browser ${n > 1 ? "are" : "is"} not in the notes file yet.`,
        mine.length ? `${counted(mine)} changed in the notes file and in this browser. The page shows the file.`
          : open.length && `${counted(open)} changed in two places.`].filter(Boolean).join(" "),
      open.length ? h("button", {onclick: tellOthers}, "Look") : h("button", {onclick: tellSaving}, "Save …")];
    }
    if (this.hidden()) this.news = [this.hidden(), h("button", {onclick: tellSaving}, "Load …")];
    this.write();
  },

  // Has another window written? Then joins that with what is here, and returns what was taken from there.
  hear(from = "another window") {
    const there = this.stored();
    if (!there || there.stamp === this.stamp) return [];
    this.stamp = there.stamp;
    // A window that knows the same newest page counts as much as this one. Of one that knows only an older page, what was
    // changed in the browser counts: that page has an older notes file. If this is the older one, the two change places.
    const like = there.newest === this.newest, later = there.newest > this.newest, has = new Set(idsIn(there.seen));
    const asked = new Set(there.aside.flatMap(a => a.ids));
    // What was undone in one window was never there in the other one either.
    const missing = (some, all) => some.filter(u => !all.some(x => x.at === u.at));
    const mine = missing(this.undone, there.undone), its = missing(there.undone, this.undone);
    const counts = one => one.id && !isKnown(there.known, one);
    forget(there, mine.flatMap(u => u.ids), key => this.now.get(key));
    forget(this, its.flatMap(u => u.ids), key => (counts(look(there, key)) ? there.now : this.came).get(key));
    this.undone = [...this.undone, ...its];
    const swap = later ? ["newest", "came", "now", "seen", "known", "saved", "aside"] : [];
    for (const k of swap) [this[k], there[k]] = [there[k], this[k]];
    this.before = there.before;             // kept until somebody throws it away
    if (like) {
      this.saved = there.saved;
      there.known.forEach(id => this.known.add(id));
    }
    // Two windows must choose the same: the version whose window has put the other one aside, or else one of the two.
    const theirs = (its, mine) => among(there.aside, mine) ? like || !same(mine.value, this.came.get(mine.key) || null)
      : like && !among(this.aside, its) && its.id > mine.id;
    // A question of the newest page is one in an older window too, whatever that uses. But if an older window uses what is a
    // question here, somebody has chosen it there.
    const [taken] = this.join(there, from, {whole: like, stays: later, theirs});
    // It is answered only with what the other window does not know, or the two would answer each other for ever.
    const known = id => has.has(id) || this.known.has(id);
    if (mine.length || idsIn(this.seen).some(id => !known(id) && (like || !asked.has(id)))
      || this.aside.some(a => !known(a.id) && !asked.has(a.id))) this.write();
    return taken;
  },

  listen() {
    const before = this.stamp;
    this.hear();
    if (this.stamp !== before) { this.rebuild(); emit("findings"); }
  },

  // ---- as findings
  rebuild() {
    this.list = [...idsOf(this.now, "note").map(([, n]) => this.finding(n)), ...this.tools].map(f => {
      const d = this.now.get(decisionOf(f.id)), holds = d && (d.decision !== "accept" || !d.said || stillSays(f, d.said));
      const decision = holds ? d : byKicad(f) ? f.decision : null, old = d && !decision ? d : null;
      return {...f, decision, old, status: f.status === "fixed" ? "fixed"
        : decision && decision.decision === "accept" ? "accepted" : "open"};
    });
  },

  // What a note is linked with was worked out by notes.py. Only for a new note, or one that names other things now, it is
  // done here.
  finding(n) {
    const made = this.made.get(n.id), names = x => ["parts", "pins", "nets", "x", "y", "side", "sheet"].map(k => x[k]);
    const {places, parts, pins, nets} = made && same(names(made.note), names(n)) ? made : linksOf(n);
    return {id: n.id, source: "note", rule: n.id, group: n.title, severity: n.severity, title: n.title,
      text: n.text || "", advice: n.suggestion || "", places, parts, pins, nets, status: n.status || "open",
      decision: null, study: null, note: n};
  },

  // How many changes are in no notes file. What another window has from the file of a newer page is in one.
  unsaved() {
    const base = this.saved || this.came;
    return keysOf(base, this.now).filter(key => !same(base.get(key), this.now.get(key))
      && !isKnown(this.known, look(this, key)) && !(this.now.has(key) && isIdle(this, key))).length;
  },

  // ---- files
  save() {
    const warning = this.change(() => {
      save(D.notes.file, writeToml(this), "application/toml");
      this.saved = new Map(this.now);
    });
    this.warned = false;                    // what is written from now on is in no file again
    toast((D.notes.now ? `Now send ${D.notes.file} back. All notes and decisions of this page are in it.`
      : `Put ${D.notes.file} beside the board. The next build and the check read it there.`) + warning);
  },

  // Takes the notes and decisions of a notes file from the computer. What this file does not have stays as it is.
  async load(file) {
    let there, taken, others, before, added;
    try { there = await readNotes(await textOf(file), file.name); }
    catch (e) { toast(`${file.name} was not taken: ${e.message}`); return; }
    const warning = this.change(() => {
      // A file that was written by hand does not say what its writer knew. If it shares something with the notes file of
      // this page, it was made from that one.
      const shared = ([key, value]) => key.startsWith("note ") ? this.came.has(key)
        : key.startsWith("decision ") && same(value, this.came.get(key));
      if (!there.versions && [...there.now].some(shared)) there = asState(there.now, this.known, true);
      const ids = new Set(idsIn(this.seen));
      before = {now: new Map(this.now), came: this.came, aside: this.aside};
      [taken, others] = this.join(there, file.name, {file: true});
      added = idsIn(this.seen).filter(id => !ids.has(id));
    });
    const undo = () => this.change(() => {
      const mine = key => { const {value, id} = look(this, key); return value && !added.includes(id)
        && !same(value, before.now.get(key)); };                                // changed again, or a note signed off
      const since = taken.filter(a => !same(a.value, look(this, a.key).value) || a.key.startsWith("note ")
        && mine(decisionOf(a.key.slice(5)))).map(a => a.key);
      const ids = added.filter(id => !since.includes(keyOf(id)));
      // What it had from its notes file is what the newest page has from its own, if one was opened meanwhile.
      const old = key => same(before.now.get(key), before.came.get(key)) ? this.came : before.now;
      forget(this, ids, key => old(key).get(key));
      this.undone = [...this.undone, {at: newId(), ids}];
      this.aside = [...this.aside, ...before.aside];                            // change() looks which are open still
    });
    const said = [taken.length && `${plural(taken.length, "change")} taken from ${file.name}.`,
      taken.some(a => a.key === "check need")
        && `A release needs ${this.now.get("check need").join(", ") || "nothing"} now.`,
      others.length && `${file.name} has another version of ${counted(others)}. What was here stays.`,
      !taken.length && !others.length && `There is nothing new in ${file.name}.`];
    toast(said.filter(Boolean).join(" ") + warning, others.length ? h("button", {onclick: tellOthers}, "Look")
      : taken.length ? h("button", {onclick: undo}, "Undo") : null);
  },
};

// ---- what a note is linked with, by the same rules as in notes.py: parts, pins and nets by their names, and its place: the
// one it gives, else those of its pins, else of its parts, else the middle of its sheet.
function linksOf(n) {
  const bare = path => path.replace(/^\/+|\/+$/g, "");
  const sheet = n.sheet ? D.sheets.findIndex(x => bare(x.path) === bare(n.sheet)) : -1;
  const pins = (n.pins || []).flatMap(pinsCalled);
  const parts = [...new Set([...(n.parts || []).flatMap(ref => at.refs.get(ref) || []), ...pins.map(p => p[0])])];
  const places = () => {
    if (n.sheet && sheet < 0) return [];                      // there is no such sheet
    if (n.x !== undefined) return [[Math.round(n.x * 1000), Math.round(n.y * 1000),
      sheet < 0 && n.side ? sideLayer(n.side) : -1, sheet]];
    const own = pins.map(([part, number]) => pinSpot(part, number, sheet)).filter(Boolean);
    const some = own.length ? own : parts.map(part => partSpot(part, sheet)).filter(Boolean);
    return some.length || sheet < 0 ? some : [[...D.sheets[sheet].size.map(v => v / 2), -1, sheet]];
  };
  return {places: places(), parts, pins, nets: [...new Set((n.nets || []).flatMap(netsCalled))]};
}

function pinsCalled(name) {                  // "U1.3" -> [[part, "3"]]
  const i = name.lastIndexOf("."), number = name.slice(i + 1);
  return (at.refs.get(name.slice(0, i)) || []).filter(part => pinOf(part, number)).map(part => [part, number]);
}

function sideLayer(side) {
  const copper = D.board ? D.board.layers.map((l, i) => i).filter(i => D.board.layers[i][2] === "copper") : [];
  return copper.length ? copper.at(side === "back" ? -1 : 0) : -1;
}

// The middle of a part on the board, else of its first symbol: [x, y, layer, sheet]. With a sheet: of its symbol there.
function partSpot(part, sheet = -1) {
  const p = D.parts[part], fp = sheet < 0 && p.fp >= 0 ? D.board.fps[p.fp] : null;
  const use = p.syms.find(u => sheet < 0 || u[0] === sheet);
  if (fp) return [...(fp[5].length ? middle(boxOf(fp[5])) : [fp[1], fp[2]]), sideLayer(fp[4] ? "back" : "front"), -1];
  return use ? [...middle(D.sheets[use[0]].syms[use[1]].slice(2, 6)), -1, use[0]] : null;
}

function pinSpot(part, number, sheet = -1) {
  const p = D.parts[part], pads = sheet < 0 && p.fp >= 0 ? at.fpPads[p.fp].map(i => D.board.pads[i]) : [];
  const pad = pads.find(x => x[1] === number);
  if (pad) return [pad[5], pad[6], pad[3].length === 1 ? pad[3][0] : -1, -1];
  for (const [i, k] of p.syms) {
    const pin = (sheet < 0 || i === sheet) && D.sheets[i].syms[k][6].find(x => x[0] === number);
    if (pin) return [pin[2], pin[3], -1, i];
  }
  return null;
}

// Where a new note belongs: the place that was clicked, else the pin or the middle of the part.
function spotOf(what) {
  const its = what.kind === "pin" ? pinSpot(what.part, what.pin) : what.parts && what.parts.length
    ? partSpot(what.parts[0]) : null;
  if (what.x === undefined && !its) return {};
  const [x, y, layer, sheet] = what.x === undefined ? its : [what.x, what.y, -1, what.sheet ?? -1];
  const where = sheet >= 0 ? {sheet: D.sheets[sheet].path}
    : {side: what.side || board.side_of(layer < 0 ? [] : [layer])};
  return {x: +(x / 1000).toFixed(3), y: +(y / 1000).toFixed(3), ...where};
}

// ---- the form
function writeNote(note, what = {}) {
  const refs = what.parts ? what.parts.map(p => D.parts[p].ref) : what.part !== undefined ? [D.parts[what.part].ref] : [];
  const given = note || tidy({severity: "medium", status: "open", author: store.read("author", ""), date: today(),
    parts: refs.filter(Boolean), pins: what.kind === "pin" ? [`${D.parts[what.part].ref}.${what.pin}`] : [],
    nets: what.net ? [netName(what.net)] : [], ...spotOf(what)});
  const field = (name, label, node) => h("label", {class: `field ${name}`}, h("span", null, label), node);
  const text = (k, attrs = {}) => h("input", {name: k, value: given[k] || "", ...attrs});
  const words = k => h("input", {name: k, value: (given[k] || []).join(", "), autocomplete: "off"});
  const area = k => h("textarea", {name: k, rows: 3, value: given[k] || ""});
  const place = given.x === undefined ? null : h("label", {class: "place"},
    h("input", {type: "checkbox", name: "place", checked: true}), ` ${placeWords(given)}`);
  const form = h("form", {class: "note"},
    field("title", "What is it?", text("title", {required: true, maxlength: LONG, autocomplete: "off"})),
    h("fieldset", null, h("legend", null, "How bad is it?"), Object.entries(WORD).map(([v, name]) => h("label", null,
      h("input", {type: "radio", name: "severity", value: v, checked: given.severity === v}), ` ${name}`))),
    field("text", "More about it", area("text")), field("suggestion", "What to do", area("suggestion")),
    h("div", {class: "three"}, field("parts", "Parts", words("parts")), field("pins", "Pins", words("pins")),
      field("nets", "Nets", words("nets"))),
    place, field("author", "Your name", text("author", {autocomplete: "name"})));
  const known = {parts: x => at.refs.has(x), pins: x => pinsCalled(x).length, nets: x => netsCalled(x).length};
  // The names in a field with commas between them. A name that has a comma itself ("+3,3V") is known to the design.
  const list = (k, entered) => {
    if (entered === (given[k] || []).join(", ")) return given[k];
    const some = typed(entered).split(","), out = [], first = n => some.slice(0, n).join(",").trim();
    while (some.length) {
      let n = some.length;
      while (n > 1 && !known[k](first(n))) n--;
      out.push(first(n));
      some.splice(0, n);
    }
    return out.filter(Boolean);
  };
  const values = () => {
    const f = new FormData(form), its = k => typed(f.get(k)), other = its("author") !== (given.author || "");
    const {x, y, side, sheet, ...rest} = given, spot = !place || f.get("place") ? {x, y, side, sheet} : {};
    return tidy({...rest, ...spot, title: its("title"), severity: f.get("severity"), text: its("text"),
      suggestion: its("suggestion"), author: its("author"), ...other && {date: today()},
      ...Object.fromEntries(Object.keys(known).map(k => [k, list(k, f.get(k))]))});
  };
  const first = values();
  const box = dialog(note ? "Edit the note" : "New note", [form], [["Cancel", null], [note ? "Save" : "Add the note", () => {
    const n = values();
    if (!n.title) { $("[name=title]", form).focus(); toast("The note needs a title."); return false; }
    const unknown = Object.keys(known).flatMap(k => (n[k] || []).filter(x => !known[k](x)));
    if (unknown.length && form.dataset.sure !== unknown.join()) {
      form.dataset.sure = unknown.join();
      toast(`Not in this design: ${unknown.join(", ")}. Press the button again to keep it as it is.`);
      return false;
    }
    if (n.author !== given.author) store.write("author", n.author || "");       // else it may be the name of somebody else
    if (!note || !same(n, first)) keepNote(tidy({...n, id: n.id || newId()}), note);
    return true;
  }, "main"]], () => !same(values(), first));
  $("[name=title]", form).focus();
}

const newId = () => "N-" + [...crypto.getRandomValues(new Uint8Array(4))].map(b => b.toString(16).padStart(2, "0")).join("");

function keepNote(note, was) {
  notes.change(() => notes.replace(noteOf(note.id), note, was));
  selectFinding(note.id, "list");
}

function setNote(f, status) {
  notes.change(() => {
    const note = notes.now.get(noteOf(f.id)) || f.note;
    if (status === "open" && notes.now.has(decisionOf(f.id))) notes.set(decisionOf(f.id), null);
    notes.set(noteOf(f.id), tidy({...note, status}));
  });
  selectFinding(f.id, "list");
}

function dropNote(f) {
  const keys = [noteOf(f.id), decisionOf(f.id)];
  let before;
  const warning = notes.change(() => {
    before = keys.filter(key => notes.now.has(key)).map(key => [key, notes.now.get(key)]);
    before.forEach(([key]) => notes.set(key, null));
  });
  select(null);
  toast(`The note is deleted.${warning}`, h("button", {onclick: () => {
    notes.change(() => before.forEach(([key, value]) => { if (!notes.now.has(key)) notes.set(key, value); }));
    selectFinding(f.id, "list");
  }}, "Undo"));
}

// ---- sign-off, for a note as for a finding of a tool: with a reason and a name
function whatFollows(list, decision) {
  const many = list.length > 1, blocking = list.some(blocks);
  if (decision === "fix") return `It stays open${blocking ? " and blocks" : ""} until it is gone.`;
  return (!blocking ? "" : many ? "They no longer block. " : "It no longer blocks. ")
    + (many ? "One of them is open again when a number in it changes, and a new one of this kind is open."
      : `It is open again when ${list[0].note ? "its title" : "a number in it"} changes.`);
}

function decide(list, decision = "accept") {
  const by = h("input", {name: "by", value: store.read("author", ""), autocomplete: "name", required: true});
  const reason = h("textarea", {name: "reason", rows: 3, required: decision === "accept"});
  const many = list.length > 1, was = list.map(f => notes.now.get(decisionOf(f.id)));
  dialog(decision === "accept" ? many ? `Accept ${list.length} findings` : "Accept this finding" : "This will be fixed", [
    h("p", null, many ? list[0].group : list[0].title),
    h("p", {class: "quiet"}, whatFollows(list, decision)),
    h("label", {class: "field"}, h("span", null, decision === "accept" ? "Why is that all right?" : "What will be done?"),
      reason),
    h("label", {class: "field"}, h("span", null, "Your name"), by),
  ], [["Cancel", null], [decision === "accept" ? "Accept" : "To be fixed", () => {
    if (decision === "accept" && !(typed(reason.value) && typed(by.value))) {
      toast("A reason and a name are needed.");
      (typed(reason.value) ? by : reason).focus();
      return false;
    }
    const d = {decision, reason: typed(reason.value), by: typed(by.value), date: today()};
    store.write("author", d.by);
    notes.change(() => list.forEach((f, i) => notes.replace(decisionOf(f.id), {...d, said: f.title}, was[i])));
    return true;
  }, "main"]], () => !!reason.value.trim());
  reason.focus();
}

// " by Ada on 2026-12-31", or as much of it as is known.
const byOn = (who, date) => (who ? ` by ${who}` : "") + (date ? ` on ${date}` : "");
const saidBy = d => (d.by === "excluded in KiCad" ? "Excluded in KiCad"
  : (d.decision === "accept" ? "Accepted" : "To be fixed") + byOn(d.by, d.date)) + (d.reason && `: ${d.reason}`);
const writtenBy = note => note.author || note.date ? `Written${byOn(note.author, note.date)}` : "";

// What a note is about, in the words of its own fields: for those who do not have the page.
const aboutWhat = note => ["parts", "pins", "nets"].flatMap(kind => note[kind] || []).join(", ");
// The place that it gives, as "at x 12, y 3.5 mm on the front of the board".
const placeWords = ({x, y, side, sheet}) => [x !== undefined && `at x ${x}, y ${y} mm`, sheet ? `on sheet ${sheet}`
  : (side || x !== undefined) && `on the ${side || "front"} of the board`].filter(Boolean).join(" ");

function undecide(f) {
  if (byKicad(f)) { toast("This was excluded in KiCad. Open it again there."); return; }
  notes.change(() => notes.set(decisionOf(f.id), null));
}

// ---- the windows about the notes as a whole
function tellSaving() {
  const n = notes.unsaved(), others = notes.others(), hidden = notes.hidden();
  const old = notes.own.some(a => a.value && !same(a.value, notes.now.get(a.key)));
  const pick = h("input", {type: "file", accept: ".toml", hidden: true,
    onchange: e => { if (e.target.files[0]) { notes.load(e.target.files[0]); box.close(); } }});
  const act = (text, more, f) => h("button", {class: "act", onclick: () => { if (f() !== false) box.close(); }},
    h("b", null, text), h("span", null, more));
  const box = dialog("Save and share", [
    D.notes.now && h("p", null, "This page was sent to you. When you are done, save the notes file and send it back."),
    hidden && h("p", {class: "warn"}, hidden),
    others.length > 0 && h("p", {class: "warn"}, `${counted(others)} changed in two places. `,
      h("button", {onclick: () => { box.close(); tellOthers(); }}, "Look")),
    act("Save the notes file", `${D.notes.file}, with ${plural(idsOf(notes.now, "note").length, "note")} and `
      + `${plural(decided(notes).length, "decision")}. ${n ? `${plural(n, "change")} not saved yet. ` : ""}`
      + (D.notes.now ? "" : "Put it beside the board."), () => notes.save()),
    act("Load a notes file", "Takes the notes and decisions of somebody else. What the file does not have stays as it is.",
      () => { pick.click(); return false; }), pick,
    act("Save this page with the notes", "One file to send. It opens in any browser without KiCad." + (old
      ? " What was changed or deleted here can still be read in it. A page that is built anew does not have that." : ""),
    () => savePage()),
    act("Copy the findings for GitHub", "The open findings as a checklist for an issue.",
      () => { copy(issueText(), "Checklist"); }),
    act("Print", "The findings, the sign-off and the parts list on paper or as a PDF file.",
      () => { setTimeout(() => print(), 50); }),
  ], [["Close", null]]);
}

// What was changed in two places: what is used now, and the other one, with a button to use that instead.
function tellOthers() {
  const shown = notes.others(), words = {
    note: v => v ? [h("b", null, v.title), ` (${WORD[v.severity].toLowerCase()}, ${v.status || "open"})`,
      v.text && h("div", null, v.text), v.suggestion && h("div", null, `What to do: ${v.suggestion}`),
      aboutWhat(v) && h("div", null, `About ${aboutWhat(v)}`), placeWords(v) && h("div", null, `Placed ${placeWords(v)}`),
      h("div", {class: "quiet"}, writtenBy(v))] : "The note is deleted",
    decision: (v, f) => v ? saidBy(v) + (f && v.decision === "accept" && v.said && !stillSays(f, v.said)
      ? ` (about “${v.said}”, so it does not count now)` : "") : "Nothing is decided",
    check: v => v ? [v].flat().join(", ") || "Nothing" : "Not set",
  };
  const box = dialog("Changed in two places", [
    h("p", {class: "quiet"}, "Both versions are kept until you throw one away."
      + (shown.length > 1 ? ` The button at the end does that for all ${shown.length}.` : "")),
    shown.map(a => {
      const [kind, id] = a.key.split(/ (.*)/s), here = notes.now.get(a.key), f = findingCalled(id), was = a.value || here;
      const name = kind === "check" ? `[check] ${id}` : f ? f.title : was.title || was.said || id;
      return h("section", {class: "two"}, h("h3", null, name),
        h("dl", null, h("dt", null, "Used now"), h("dd", null, words[kind](here, f)),
          h("dt", null, `From ${a.from}`), h("dd", null, words[kind](a.value, f))),
        h("button", {onclick: () => { notes.change(() => notes.choose(a)); box.close(); tellOthers(); }},
          "Use this one instead"));
    }),
  ], [["Throw the others away", () => { notes.change(() => notes.settle(shown)); }], ["Close", null]]);
}

// The page with everything in it, for somebody else. It is a document of its own: its notes do not mix with those of the
// page it was made from, and only what is changed in it counts as not saved. Its name is another one than `build` gives, or
// the next page would be written over what somebody has sent back.
function savePage() {
  notes.listen();
  const page = own.cloneNode(true), data = JSON.parse($("#data", own).textContent);
  data.key = `${data.key.split("-")[0]}-${newId()}`;
  data.notes = {...data.notes, now: [...notes.now].filter(([key]) => !isIdle(notes, key)), seen: inOrder(notes),
    copied: new Date().toISOString()};
  $("#data", page).textContent = JSON.stringify(data).replaceAll("<", "\\u003c");
  save(`${fileName()}_review_with_notes.html`, "<!DOCTYPE html>\n" + page.outerHTML + "\n", "text/html");
  toast("The page is saved with all notes and decisions in it.");
}

// The findings as a text for an issue on GitHub.
function issueText() {
  const clean = t => t.replace(/[\\`*_[\]<>|#@]/g, "\\$&").replace(/\s+/g, " ");
  const list = allFindings().filter(isOpen), out = [`# Review of ${clean(fullName())}`, ""];
  out.push(`Open findings: ${list.length}. Those that block the release: ${list.filter(blocks).length}.`, "");
  for (const g of findings.groups(list)) {
    const some = g.list.length > 12 ? g.list.slice(0, 12) : g.list;
    if (g.list.length > 1) out.push(`**${clean(g.name)}** (${g.list.length})`, "");
    for (const f of some) {
      const p = f.places[0], where = !p ? "" : p[3] >= 0 ? ` (sheet ${clean(sheetName(p[3]))})`
        : ` (x ${mm(p[0], 2)}, y ${mm(p[1], 2)} mm)`;
      out.push(`- [ ] ${f.severity === "high" ? "**Blocks:** " : ""}${clean(f.title)}${where} \`${f.id}\``);
      if (f.text) out.push(`  ${clean(f.text)}`);
      if (f.advice) out.push(`  What to do: ${clean(f.advice)}`);
      if (f.note && aboutWhat(f.note)) out.push(`  About ${clean(aboutWhat(f.note))}`);
    }
    if (some.length < g.list.length) out.push(`- and ${g.list.length - some.length} more`);
    out.push("");
  }
  return out.join("\n");
}
