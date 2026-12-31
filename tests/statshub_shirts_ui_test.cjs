/* Choosing a shirt number, from a real answer piped in: pick, type, a taken number, save. */
const assert = require("node:assert/strict");
const flat = (kids) => kids.flat(Infinity).filter((x) => x != null && x !== false);
class Node { constructor(tag, props, kids) { this.tag = tag; this.props = props || {}; this.kids = flat(kids); this.disabled = this.props.disabled; } replaceChildren(...kids) { this.kids = flat(kids); } querySelector() { return null; } }
const h = (tag, props, ...kids) => new Node(tag, props, kids);
const words = (n) => n instanceof Node ? n.kids.map(words).join(" ") : String(n);
const seek = (n, test) => n instanceof Node ? (test(n) ? n : n.kids.map((k) => seek(k, test)).find(Boolean)) : undefined;
const find = (n, at) => seek(n, (x) => x.props["data-at"] === at);
const { board } = JSON.parse(require("fs").readFileSync(0, "utf8"));
global.document = { activeElement: null };
const sent = []; let one;
const files = [];
global.HQ = { upload: async (path, file) => { files.push([path, file]); if (file === "bad") throw new Error("No clear background"); return { id: 9, kind: path.split("/").at(-1), card: "data:x" }; }, pages: {}, h, T: (x) => x, link: h, section: (title, more, ...kids) => h("section", null, title, kids), empty: h, note: (x) => x, avatar: () => h("i"), toast: () => {},
  private: async (path, body) => { sent.push([path, body]); if (body.do) return { ...board, players: board.players.map((p) => p.id === one.id ? { ...p, own: body.do === "send" ? "waiting" : null } : p) }; if (body.number === 13) throw new Error("Sorry"); return { ...board, players: board.players.map((p) => p.id === body.player ? { ...p, number: body.number, chosen: true } : p) }; } };
require("../static/statshub/shirts.js");
(async () => {
  const page = HQ.shirts.editor(board, { id: 5 }, { id: 1 }), taken = board.players.find((p) => p.chosen), [first, two] = board.players.filter((p) => !p.chosen);
  one = first;
  const type = (v) => find(page, "number").props.oninput({ currentTarget: { value: v } }), send = () => seek(page, (x) => x.tag === "form").props.onsubmit({ preventDefault() {} });
  assert.ok(words(page).includes("you chose this number") && !find(page, "save") && !/undefined|null|NaN/.test(words(page)), words(page));
  find(page, "n" + one.id).props.onclick(); assert.ok(find(page, "save").disabled);
  for (const wrong of ["0", "100", "4.5", "x"]) { type(wrong); assert.ok(find(page, "save").disabled, wrong); }
  type(String(taken.number)); assert.ok(find(page, "save").disabled && words(page).includes("another number first"));
  await send(); assert.equal(sent.length, 0);
  type(String(two.number)); assert.ok(!find(page, "save").disabled && words(page).includes("gets another one"));
  type("13"); await send(); await new Promise((r) => setTimeout(r)); assert.ok(words(page).includes("Sorry") && find(page, "save"));
  const free = [...Array(99).keys()].map((n) => n + 1).find((n) => n !== 13 && !board.players.some((p) => p.number === n));
  type(String(free)); await send(); await new Promise((r) => setTimeout(r));
  assert.deepEqual(sent.at(-1), ["/api/me/shirts/1/5", { player: one.id, number: free }]); assert.ok(!find(page, "save"));
  /* A picture of their own: file, what it is, the card, sent, taken back. */
  const wait = () => new Promise((r) => setTimeout(r)), pick = (file) => find(page, "file").props.onchange({ currentTarget: { files: [file] } }), tap = async (at) => { find(page, at).props.onclick(); await wait(); };
  find(page, "n" + one.id).props.onclick(); assert.ok(find(page, "file") && !find(page, "drawing") && !find(page, "use") && !find(page, "remove"));
  pick("bad"); await tap("drawing"); assert.ok(words(page).includes("No clear background") && !find(page, "use"));
  pick("good"); assert.ok(!words(page).includes("No clear background")); await tap("photo"); await tap("drawing");
  assert.deepEqual(files.at(-1), [`/api/me/picture/1/5/${one.id}/drawing`, "good"]); assert.ok(find(page, "drawing").disabled && !find(page, "photo").disabled);
  await tap("use"); assert.deepEqual(sent.at(-1), ["/api/me/picture/1/5", { do: "send", id: 9 }]); assert.ok(words(page).includes("not approved yet") && !find(page, "use"));
  await tap("remove"); assert.deepEqual(sent.at(-1), ["/api/me/picture/1/5", { do: "remove", player: one.id }]); assert.ok(!find(page, "remove"));
  console.log("shirts and pictures: ok");
})().catch((err) => { console.error(err); process.exit(1); });
