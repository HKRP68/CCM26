/* Two players compared, from real answers piped in: only the figures that fit them, and no empty ones. */
const assert = require("node:assert/strict");
const flat = (kids) => kids.flat(Infinity).filter((x) => x != null && x !== false);
class Node { constructor(tag, props, kids) { this.tag = tag; this.props = props || {}; this.kids = flat(kids); } }
const h = (tag, props, ...kids) => new Node(tag, props, kids);
const all = (n) => n instanceof Node ? [n, ...n.kids.flatMap(all)] : Array.isArray(n) ? flat(n).flatMap(all) : [];
const words = (n) => Array.isArray(n) ? flat(n).map(words).join(" ") : n instanceof Node ? words(n.kids) : String(n);
const answers = JSON.parse(require("fs").readFileSync(0, "utf8"));
let answer;
globalThis.HQ = { h, DASH: "–", show: (v) => v == null ? "–" : String(v), plural: (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`, link: (to, p, ...k) => h("a", p, ...k), section: (t, m, ...k) => h("section", null, t, ...k),
  note: (t) => h("p", null, t), choice: () => h("div"), select: () => h("div"), grid: () => h("table"), empty: (t) => h("p", null, t), when: String, avatar: () => h("i"), icon: () => h("i"), go() {},
  get: async (path) => path.includes("a=") ? answer : { names: [answer.a.name, answer.b.name] } };
require("../static/statshub/archive.js");
(async () => {
  for (const d of answers) {
    answer = d;
    const page = await HQ.archive.versus({ L: (x) => x, one: null }, "/x", ["kind.players", "a." + d.a.name, "b." + d.b.name]), text = words(page);
    assert.equal(/Strike rate/.test(text), d.on !== "bowl", d.on);
    assert.equal(/Economy/.test(text), d.on !== "bat", d.on);
    for (const panel of all(page).filter((n) => /panel versus/.test(n.props.class || ""))) assert.ok(panel.kids.every((k) => k instanceof Node), "a stray " + panel.kids.filter((k) => !(k instanceof Node)));
    for (const bar of all(page).filter((n) => n.props.style && n.props.style.width)) assert.ok(parseFloat(bar.props.style.width) >= 0 && parseFloat(bar.props.style.width) <= 100, bar.props.style.width);
  }
  console.log("versus pages: ok " + answers.length);
})().catch((e) => { console.error(e); process.exit(1); });
