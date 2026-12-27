/* A club's coaches as everyone sees them, the reminder on My club, and how money is written. */
const assert = require("node:assert/strict");
const text = (x) => x == null || x === false ? "" : Array.isArray(x) ? x.map(text).join("") : typeof x === "object" ? text(x.kids) : String(x);
let hook = () => null;
const h = (tag, attrs, ...kids) => hook(tag, attrs) || ({ tag, attrs: attrs || {}, kids });
global.HQ = { pages: {}, h, icon: () => "", more: () => "", DASH: "–", crest: () => "", choice: () => "", grid: (...kids) => kids, link: (to, attrs, ...kids) => h("a", { ...attrs, to }, ...kids), T: (x) => "/t/1/" + x, section: (title, _more, ...kids) => h("section", null, title, ...kids), empty: h, note: (x) => x, plural: (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}` };
require("../static/statshub/coaches.js");
const { mine, staff } = JSON.parse(require("fs").readFileSync(0, "utf8"));
assert.deepEqual([4e7, 246e4, 1.05e7, -21e5, 0].map(HQ.coaches.money), ["4 Cr", "24.6 lakh", "1.05 Cr", "−21 lakh", "0 lakh"]);
const shown = text(HQ.coaches.show(staff));
assert.ok(shown.includes("Stephen Fleming") && shown.includes("Head Coach") && shown.includes("★★★") && !/undefined|null|NaN/.test(shown), shown);
assert.equal(HQ.coaches.show(null), null); assert.equal(HQ.coaches.reminder({}), null);
assert.ok(text(HQ.coaches.show([])).includes("No coach yet"));
const line = HQ.coaches.reminder({ id: 7, coaches: mine.state });
assert.ok(text(line).includes(mine.state.words) && JSON.stringify(line).includes("/t/1/coaches/7"));

/* An open page is drawn again for whatever is new, and not for the clock alone. */
(async () => {
  let beat, time = 1e12, answer, draws = 0;
  const kinds = [{ key: "head", name: "Head Coach", about: "" }];
  const board = { status: "done", grant: 1e8, seconds: 60, rounds: 4, rev: 9, seats: 40000, tv: 3e5, left: 9, turn: null, order: [1], next: [], log: [], kinds, coaches: [], played: false, clubs: [{ team: 1, purse: 1e7, value: 1e7, sponsor: null, staff: [] }] };
  global.setInterval = (go) => { beat = go; return 1; }; global.clearInterval = () => {}; Date.now = () => time;
  global.document = { activeElement: null, hidden: false };
  global.fetch = async () => ({ status: 200, ok: true, json: async () => answer });
  Object.assign(HQ, { teams: { 1: { id: 1, name: "Chennai", short: "CSK" } }, mine: [] });
  const box = { isConnected: true, querySelector: () => null, replaceChildren(...kids) { draws++; this.kids = kids; } };
  answer = board;
  hook = (tag, attrs) => attrs && attrs.class === "coaches" ? box : null;
  await HQ.pages.coaches({ args: [] }, { tournament: { id: 1 }, fixtures: [] });
  const look = async (fresh) => { answer = fresh; time += 61e3; await beat(); };
  assert.ok(draws === 1 && !text(box).includes("The richest clubs"));
  await look({ ...board, left: 3 }); assert.equal(draws, 1);
  await look({ ...board, played: true }); assert.equal(draws, 2);
  assert.ok(text(box).includes("The richest clubs"));

  /* A new season before the draft: who stayed, and a sponsor that can still be changed. */
  hook = () => null;
  const offer = { key: "safe", title: "Safe", name: "Crease Line Cement", match: 5e5, win: 0, playoff: 0, about: "" };
  const own = { over: false, team: 1, purse: 1e8, fees: 21e5, gate: null, ticket: 100, tickets: [100], sponsor: { name: "Toss Up Games", match: 3e5, win: 0, playoff: 1e7 }, offers: [offer], played: 0, targets: [], wishes: [], can: [], book: [], seats: { now: 45000, more: 5000, price: 4e6, most: 60000, brings: 312500 },
    staff: [{ id: 5, name: "Stephen Fleming", kind: "head", stars: 3, fee: 21e5, owed: 0, kept: true }] };
  const drawn = (mine, more) => { const page = { replaceChildren(...kids) { this.kids = kids; } }; hook = (tag, attrs) => attrs && attrs.class === "coaches" ? page : null; HQ.coaches.screen({ ...board, status: "setup", mine, ...more }, { id: 1 }, { tournament: { id: 1 } }); return text(page); };
  const early = drawn(own);
  for (const words of ["stay with you", "stayed from last season", "Let go", "Toss Up Games", "Take this offer"]) assert.ok(early.includes(words), words);
  assert.ok(early.includes("45,000 seats") && early.includes("cost 40 lakh") && early.includes("about 3 lakh more"), early);
  const wanted = { id: 5, name: "Stephen Fleming", kind: "head", stars: 3, price: 4e7, fee: 21e5, team: null };
  const bid = drawn({ ...own, counter: { no: null, left: 2 } }, { status: "live", counter: 20, turn: { team: 1, round: 1, pick: 1, no: 0, next: [] }, coaches: [wanted], bid: { n: 3, coach: 5, price: 5e7, team: 2, by: 2, least: 525e5 } });
  assert.ok(bid.includes("5 Cr for Stephen Fleming") && bid.includes("At least 5.25 Cr") && bid.includes("2 more picks"), bid);
  const played = drawn({ ...own, offers: [] });
  assert.ok(played.includes("Toss Up Games") && !played.includes("Take this offer") && !played.includes("still change"));
  console.log("coaches: ok");
})().catch((e) => { console.error(e); process.exit(1); });
