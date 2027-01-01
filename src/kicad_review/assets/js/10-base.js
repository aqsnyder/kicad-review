// Small helpers for everything else. Text from the project only ever goes into the page through these: as text of a node
// or as an attribute, never as HTML.

let own;                                   // the page as it was written, to save it again with new notes

const $ = (query, node = document) => node.querySelector(query);
const $$ = (query, node = document) => [...node.querySelectorAll(query)];
const clamp = (v, low, high) => Math.min(high, Math.max(low, v));
const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;

// h("button", {class: "x", onclick: f}, "text", node, [more], null) makes an element, s(...) one of a drawing.
function h(tag, props, ...children) {
  return build(document.createElement(tag), props, children);
}

function s(tag, props, ...children) {
  return build(document.createElementNS("http://www.w3.org/2000/svg", tag), props, children);
}

function build(node, props, children) {
  for (const [key, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false && !key.startsWith("aria-")) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "style") for (const [k, v] of Object.entries(value)) node.style.setProperty(k, v);
    else if (key === "value" || key === "checked") node[key] = value;
    else node.setAttribute(key, value === true && !key.startsWith("aria-") ? "" : value);
  }
  node.append(...children.flat(Infinity).filter(c => c !== null && c !== undefined && c !== false));
  return node;
}

// A text whose words are not broken. Only a long name may go on in the next line, behind a sign in it or many letters.
const PIECE = /[^\p{L}\p{N}.]*[\p{L}\p{N}.]{1,24}[^\p{L}\p{N}.([{~<]*|\S+/gu;
const loose = text => text.split(/(\S{17,})/).flatMap((some, i) =>
  i % 2 ? some.match(PIECE).flatMap(piece => [piece, h("wbr")]) : some);

// Draws a box anew. The control in it that had the focus has it again: the one with the same data-id, or the same words. If
// that is gone, the box has it, so that the next Tab goes on from here.
function renew(box, ...nodes) {
  const old = document.activeElement, held = old !== box && box.contains(old), i = held && alike(box, old).indexOf(old);
  box.replaceChildren(...nodes);
  if (held) (alike(box, old)[i] || box).focus({preventScroll: true});
}

function alike(box, node) {
  const name = n => n.dataset.id || `${n.tagName} ${n.textContent}`;
  return $$("a, button, input, select, summary, [tabindex]", box).filter(n => name(n) === name(node));
}

// What happened is told to whoever wants to know: on("select", f), emit("select", what).
const listeners = {};
const on = (name, f) => (listeners[name] ||= []).push(f);
const emit = (name, ...what) => (listeners[name] || []).forEach(f => f(...what));

// Lengths are whole micrometres in the data and millimetres on the screen.
function mm(um, digits = 3) {
  return (um / 1000).toFixed(digits).replace(/\.?0+$/, "") || "0";
}

function when(iso) {
  const t = new Date(iso);
  return isNaN(t) ? iso : t.toLocaleString([], {dateStyle: "medium", timeStyle: "short"});
}

// Only links to the web are links. Anything else ("~", a file, a script) stays text.
function link(address, text = address) {
  return /^https?:\/\//i.test(address)
    ? h("a", {href: address, target: "_blank", rel: "noopener noreferrer"}, text) : h("span", null, text);
}

// The browser's own storage. A browser that has it switched off only forgets.
const store = {
  read(key, otherwise = null) {
    try {
      const text = localStorage.getItem("kicad-review:" + key);
      return text === null ? otherwise : JSON.parse(text);
    } catch { return otherwise; }
  },
  write(key, value) {
    try {
      if (value === null) localStorage.removeItem("kicad-review:" + key);
      else localStorage.setItem("kicad-review:" + key, JSON.stringify(value));
      return true;
    } catch { return false; }
  },
};

// A short message: at the bottom of the page, or beside the buttons of the window that is open. What it gives back hides
// this message, and no later one.
let toastTimer;
function toast(text, action = null) {
  const box = $("#toast"), open = $$("dialog[open] footer").at(-1), said = h("span", null, text);
  const hide = () => { if (said.isConnected) box.hidden = true; };
  open ? open.prepend(box) : $("#app").append(box);
  box.setAttribute("role", open ? "alert" : "status");
  box.replaceChildren(said, action || "");
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(hide, action ? 9000 : clamp(80 * text.length, 3500, 9000));
  if (action) action.addEventListener("click", hide);
  return hide;
}

function save(name, text, type) {
  const address = URL.createObjectURL(new Blob([text], {type}));
  const a = h("a", {href: address, download: name});
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(address), 60000);
}

// Copies a text. more: what there is to say about it. A browser that does not allow it shows the text to copy by hand.
async function copy(text, what, more = "") {
  try {
    await navigator.clipboard.writeText(text);
    toast(`${what} copied.${more && ` ${more}`}`);
  } catch {
    const area = h("textarea", {class: "copy", readonly: true, value: text, rows: 16});
    dialog(`Copy the ${what.toLowerCase()} from here`, [more && h("p", null, more), area], [["Close", null]]);
    area.focus();
    area.select();
  }
}

// A window over the page. buttons: [[text, what to do or null to close, class], ...]. `keep` says whether something in it
// would be lost: then neither Esc nor a click beside it closes it without a question.
function dialog(title, content, buttons, keep = () => false) {
  const box = h("dialog", {class: "dialog", "aria-label": title});
  const hush = () => { if (box.contains($("#toast"))) $("#toast").hidden = true; };        // what it had to say is over
  const from = document.activeElement, home = from.closest("[tabindex]");       // where the focus was, and goes back to
  let field = null;                         // where the hand was when the question came
  const sure = h("div", {class: "sure", hidden: true}, h("span", null, "Throw away what you typed?"),
    h("button", {onclick: () => { sure.hidden = true; if (field) field.focus(); }}, "Keep writing"),
    h("button", {class: "danger", onclick: () => box.close()}, "Throw away"));
  const leave = () => {
    hush();
    if (!keep()) { box.close(); return; }
    if (sure.hidden) field = document.activeElement;
    sure.hidden = false;
    $("button", sure).focus();
  };
  // Esc is taken as a key, wherever it is pressed: a browser may close a window at the second Esc without asking the page.
  // A window that was closed a moment ago is still there, but not open.
  const esc = e => { if (e.key === "Escape" && box.open && box === $$("dialog[open]").at(-1)) { e.preventDefault();
    e.stopPropagation(); leave(); } };
  box.append(h("header", null, h("h2", null, title), h("button", {class: "x", title: "Close", onclick: leave}, "✕")),
    h("div", {class: "body"}, content), sure,
    h("footer", null, buttons.map(([text, act, kind]) =>
      h("button", {class: kind, onclick: () => { hush(); if (!act) leave(); else if (act(box) !== false) box.close(); }},
        text))));
  const stay = e => { if (keep()) e.preventDefault(); };   // the page is closed or loaded again
  document.addEventListener("keydown", esc, true);
  addEventListener("beforeunload", stay);
  box.addEventListener("cancel", e => { e.preventDefault(); leave(); });
  box.addEventListener("keydown", e => {                // Enter in a field of one line is the main button
    if (e.key !== "Enter" || e.isComposing || !e.target.matches("input:not([type])")) return;
    e.preventDefault();
    $("footer .main", box).click();
  });
  box.addEventListener("mousedown", e => { if (e.target === box) leave(); });
  box.addEventListener("close", () => {
    document.removeEventListener("keydown", esc, true);
    removeEventListener("beforeunload", stay);
    if (box.contains($("#toast"))) $("#app").append($("#toast"));
    box.remove();
    if (home && !from.isConnected) (alike(home, from)[0] || home).focus({preventScroll: true});       // it was drawn anew
  });
  document.body.append(box);
  box.showModal();
  return box;
}
