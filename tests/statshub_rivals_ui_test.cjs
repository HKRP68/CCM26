/* Rivalries from real answers piped in: the list, and one pair with its players to watch. */
const assert = require("node:assert/strict");
const flat = (kids) => kids.flat(Infinity).filter((x) => x != null && x !== false);
class Node { constructor(tag, props, kids) { this.tag = tag; this.props = props || {}; this.kids = flat(kids); } }
const h = (tag, props, ...kids) => new Node(tag, props, kids);
const words = (n) => Array.isArray(n) ? flat(n).map(words).join(" ") : n instanceof Node ? words(n.kids) : String(n);
const { board, one, teams } = JSON.parse(require("fs").readFileSync(0, "utf8"));
let answer = board;
global.HQ = { pages: {}, h, tid: 1, teams, DASH: "–", crest: () => null, avatar: () => null, T: (x) => "/t/1/" + x, link: (to, props, ...kids) => h("a", { ...props, to }, kids), get: async () => answer, note: (x) => h("p", null, x), when: (x) => x.slice(0, 10),
  section: (title, more, ...kids) => h("section", null, title, kids), empty: (...kids) => h("p", null, kids), plural: (n, a, b) => `${n} ${n === 1 ? a : b || a + "s"}` };
require("../static/statshub/rivals.js");
(async () => {
  const sound = (page) => { const text = words(page); assert.ok(!/undefined|null|NaN|\[object/.test(text), text); return text; };
  let text = sound(await HQ.pages.rivals({ args: [] }));
  assert.ok(text.includes("Rivalry matches") && /Match \d+/.test(text) && /lead \d|Level at/.test(text), text);
  answer = one; text = sound(await HQ.pages.rivals({ args: [String(one.a), String(one.b)] }));
  for (const part of ["Players to watch", "Their matches", one.lead, "strike rate", "economy"]) assert.ok(text.includes(part), part + ": " + text);
  answer = { rivals: [] }; assert.ok(sound(await HQ.pages.rivals({ args: [] })).includes("No rivals yet"));
  console.log("rivals: ok");
})().catch((err) => { console.error(err); process.exit(1); });
