/* Choosing the captain, from a real answer piped in: pick, read what it costs, save, and the reminder on My club. */
const assert = require("node:assert/strict");
const flat = (kids) => kids.flat(Infinity).filter((x) => x != null && x !== false);
class Node { constructor(tag, props, kids) { this.tag = tag; this.props = props || {}; this.kids = flat(kids); } replaceChildren(...kids) { this.kids = flat(kids); } querySelector() { return null; } }
const h = (tag, props, ...kids) => new Node(tag, props, kids);
const words = (n) => n instanceof Node ? n.kids.map(words).join(" ") : String(n);
const find = (n, at) => n instanceof Node ? (n.props["data-at"] === at ? n : n.kids.map((k) => find(k, at)).find(Boolean)) : undefined;
const { board, next, now } = JSON.parse(require("fs").readFileSync(0, "utf8"));
global.document = { activeElement: null };
const sent = [], own = { id: 5, t: 1, captain: { name: null, words: "No captain is set." } };
global.HQ = { pages: {}, h, mine: [own], T: (x) => "/t/1/" + x, link: (to, props, ...kids) => h("a", { ...props, to }, kids), section: (title, more, ...kids) => h("section", null, title, kids), empty: h, note: (x) => x, plural: (n, one, many) => `${n} ${n === 1 ? one : many}`, toast: () => {}, get: async () => ({}),
  private: async (path, body) => { sent.push([path, body]); return { ...board, captain: body.captain, state: { name: "New", words: null } }; } };
require("../static/statshub/captain.js");
(async () => {
  assert.match(words(HQ.captain.reminder(own, {})), /Name your captain/); assert.equal(HQ.captain.reminder({ ...own, captain: { name: "A", words: null } }, {}), null);
  assert.match(words(HQ.captain.reminder({ ...own, captain: { name: "A", words: "A is injured" } })), /needs a look/); assert.equal(HQ.captain.reminder({}, {}), null);
  const page = HQ.captain.editor(board, { id: 5 }, { id: 1 });
  assert.ok(words(page).includes("is your captain") && words(page).includes("A captain from here gives") && !find(page, "save"));
  assert.ok(!/undefined|null|NaN/.test(words(page)), words(page));
  find(page, "c" + now).props.onclick(); assert.ok(!find(page, "save"));          // already the captain
  find(page, "c" + next).props.onclick();
  assert.ok(words(page).includes("isn't in your saved Playing XI") && words(page).includes("costs your team 3 unity"), words(page));
  await find(page, "save").props.onclick();
  assert.deepEqual(sent, [["/api/me/captain/1/5", { captain: next }]]); assert.equal(own.captain.name, "New"); assert.ok(!find(page, "save"));
  console.log("captain screen: ok");
})().catch((err) => { console.error(err); process.exit(1); });
