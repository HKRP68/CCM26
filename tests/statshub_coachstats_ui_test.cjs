/* Coach stats from real answers piped in: the table, one kind, all seasons, and one coach. */
const assert = require("node:assert/strict");
const flat = (kids) => kids.flat(Infinity).filter((x) => x != null && x !== false);
class Node { constructor(tag, props, kids) { this.tag = tag; this.props = props || {}; this.kids = flat(kids); } replaceChildren(...kids) { this.kids = flat(kids); } }
const h = (tag, props, ...kids) => new Node(tag, props, kids);
const words = (n) => Array.isArray(n) ? flat(n).map(words).join(" ") : n instanceof Node ? words(n.kids) : String(n);
const { table, page, idle, teams } = JSON.parse(require("fs").readFileSync(0, "utf8"));
let answer = table; const picks = {};
global.HQ = { pages: {}, h, tid: 1, teams, mine: [], DASH: "–", icon: () => null, crest: () => null, T: (x) => "/t/1/" + x, link: (to, props, ...kids) => h("a", { ...props, to }, kids), get: async () => answer, note: (x) => x, more: () => null,
  section: (title, more, ...kids) => h("section", null, title, kids), empty: (...kids) => h("p", null, kids), plural: (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`, form: (x) => h("i", null, x.join("")),
  choice: (list, now, set, label) => { picks[label] = set; return h("div", null, list.map((x) => x[1])); }, grid: (cols, rows) => h("table", null, cols.map((c) => c[0]), rows.map((r) => cols.map((c) => c[1](r)))),
  club: { coat: (team, line, figures, name) => h("div", null, name, line, figures.flat()) } };
require("../static/statshub/coaches.js"); require("../static/statshub/coachstats.js");
(async () => {
  const box = await HQ.coachStats(), sound = () => { const text = words(box); assert.ok(!/undefined|null|NaN|\[object/.test(text), text); return text; };
  assert.ok(sound().includes("Won 1 of 1, 1 in a row at best") && !sound().includes("Michael Hussey"));
  picks["Kind of coach"](""); assert.ok(sound().includes("Stephen Fleming") && sound().includes("Michael Hussey") && sound().includes("100%"));
  picks["Kind of coach"]("bat"); assert.ok(sound().includes("Run rate") && !sound().includes("Stephen Fleming"));
  picks["Kind of coach"]("spin"); assert.ok(sound().includes("Nobody yet") || sound().includes("Spin Coach") || sound().includes("Mat"));
  picks["Kind of coach"](""); picks["Which seasons"]("all"); assert.ok(sound().includes("2 seasons") && sound().includes("Titles"));
  answer = page; let text = words(await HQ.pages.coachstats({ args: ["1"] })); assert.ok(!/undefined|null|NaN/.test(text), text);
  for (const part of ["Stephen Fleming", "Head Coach", "The work", "Signed for", "Each win cost", "Matches"]) assert.ok(text.includes(part), part);
  answer = idle; text = words(await HQ.pages.coachstats({ args: ["2"] })); assert.ok(text.includes("not signed yet") && !/undefined|null|NaN/.test(text), text);
  console.log("coach stats: ok");
})().catch((err) => { console.error(err); process.exit(1); });
