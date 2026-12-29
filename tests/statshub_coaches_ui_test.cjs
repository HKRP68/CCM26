/* A club's coaches as everyone sees them, the reminder on My club, and how money is written. */
const assert = require("node:assert/strict");
const text = (x) => x == null || x === false ? "" : Array.isArray(x) ? x.map(text).join("") : typeof x === "object" ? text(x.kids) : String(x);
let hook = () => null, choose = () => "";
const h = (tag, attrs, ...kids) => hook(tag, attrs) || ({ tag, attrs: attrs || {}, kids });
global.HQ = { pages: {}, h, icon: () => "", more: () => "", DASH: "–", crest: () => "", choice: (...given) => choose(...given), grid: (...kids) => kids, link: (to, attrs, ...kids) => h("a", { ...attrs, to }, ...kids), T: (x) => "/t/1/" + x, section: (title, _more, ...kids) => h("section", null, title, ...kids), empty: h, note: (x) => x, plural: (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}` };
require("../static/statshub/coaches.js");
const { mine, staff } = JSON.parse(require("fs").readFileSync(0, "utf8"));
assert.deepEqual([4e7, 246e4, 1.05e7, -21e5, 0].map(HQ.coaches.money), ["4 Cr", "24.6 lakh", "1.05 Cr", "−21 lakh", "0 lakh"]);
const shown = text(HQ.coaches.show(staff));
assert.ok(shown.includes("Stephen Fleming") && shown.includes("Head Coach") && shown.includes("★★★") && !/undefined|null|NaN/.test(shown), shown);
assert.equal(HQ.coaches.show(null), null); assert.equal(HQ.coaches.reminder({}), null);
assert.ok(text(HQ.coaches.show([])).includes("No coach yet"));
const line = HQ.coaches.reminder({ id: 7, coaches: mine.state });
for (const state of ["ok", "over"]) assert.equal(HQ.coaches.reminder({ id: 7, coaches: { state, words: "x" } }), null);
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
  /* A price that can't be read is never sent, and a new pick of the same club asks again. */
  const walk = (x, found) => { if (Array.isArray(x)) x.forEach((y) => walk(y, found)); else if (x && typeof x === "object") { if (x.attrs && x.attrs["data-at"]) found[x.attrs["data-at"]] = x.attrs; walk(x.kids, found); } return found; };
  const sent = [], turn = { team: 1, round: 1, pick: 1, n: 0, next: [] };
  let now = { ...board, status: "live", counter: 20, turn, coaches: [wanted], mine: { ...own, can: [5], purse: 9e7 } }, page;
  HQ.private = async (_to, body) => { if (body) sent.push(body); return now; }; HQ.toast = () => {}; HQ.initData = "x"; global.HQ.mine = [{ id: 1, t: 1, coaches: {} }];
  hook = (tag, attrs) => attrs && attrs.class === "coaches" ? (page = { isConnected: true, querySelector: () => null, replaceChildren(...kids) { this.kids = kids; } }) : null;
  HQ.coaches.screen(now, { id: 1 }, { tournament: { id: 1 } });
  const at = () => walk(page.kids, {});
  at().s5.onclick();
  for (const wrong of ["", "5.5.5", "abc", "-5", "5.555"]) { at().p5.oninput({ target: { value: wrong } }); await at().s5.onclick(); }
  assert.deepEqual(sent, []); assert.ok(text(page).includes("Give the price in crore"));
  at().p5.oninput({ target: { value: " 5,5 " } }); await at().s5.onclick(); assert.deepEqual([sent.length, sent[0].price], [1, 55e6]);
  at().pass.onclick(); assert.ok(text(page).includes("Pass: sure?"));
  now = { ...now, turn: { ...turn, n: 1, pick: 2 } }; time += 61e3; await beat();
  assert.ok(!text(page).includes("Pass: sure?")); assert.equal(sent.length, 1);
  hook = () => null;
  const played = drawn({ ...own, offers: [] });
  assert.ok(played.includes("Toss Up Games") && !played.includes("Take this offer") && !played.includes("still change"));

  /* After the draft: the club shop, the stadium and the physio, each behind its own button. */
  const item = (more) => ({ key: "x", kind: "shop", title: "Caps", about: "", price: 2e6, need: 0, home: false, only_win: false, low: 1e5, high: 15e4, have: false, earned: 0, ...more });
  const doc = (more) => ({ name: "John Gloster", stars: 3, price: 7e6, fee: 6e5, fewer: 45, shorter: true, team: null, ...more });
  let show; choose = (items, now, pick) => { if (items.some((i) => i && i[0] === "earn")) show = pick; return items.map((i) => i[1]); };
  sent.length = 0;
  const rich = { ...own, offers: [], fans: { now: 52000, steps: [{ need: 50000, bonus: 1e6, done: true }, { need: 75000, bonus: 2e6, done: false }] },
    shop: [item({ key: "caps" }), item({ key: "shirts", title: "Team shirts", have: true, earned: 125e4 }), item({ key: "bats", title: "Signed bats", only_win: true, high: 32e4 }), item({ key: "club", title: "Club TV", need: 80000 }), item({ key: "food", kind: "ground", title: "Food court", home: true, price: 2e8 })],
    physio: { mine: null, walked: "Ben Langley", all: [doc(), doc({ name: "Andrew Leipus", team: 2 })] } };
  now = { ...board, mine: rich };
  hook = (tag, attrs) => attrs && attrs.class === "coaches" ? (page = { isConnected: true, querySelector: () => null, replaceChildren(...kids) { this.kids = kids; } }) : null;
  HQ.coaches.screen(now, { id: 1 }, { tournament: { id: 1 } });
  assert.ok(text(page).includes("Earn more") && text(page).includes("Physio") && !text(page).includes("Club shop"));
  show("earn");
  for (const words of ["23,000 to go", "Earned 12.5 lakh so far", "about 3.2 lakh after a win", "Opens at 80,000 fans", "Food court"]) assert.ok(text(page).includes(words), words + ": " + text(page));
  assert.ok(at().iclub.disabled && at().ifood.disabled && !at().icaps.disabled && !at().ishirts);
  at().icaps.onclick(); assert.equal(sent.length, 0); await at().icaps.onclick(); assert.deepEqual(sent[0], { do: "buy", item: "caps" });
  show("physio");
  assert.ok(text(page).includes("Ben Langley has left") && text(page).includes("45% fewer injuries, long ones a match shorter") && !text(page).includes("Andrew Leipus"));
  at().every.onclick(); assert.ok(text(page).includes("Andrew Leipus") && !at()["hAndrew Leipus"]);
  at()["hJohn Gloster"].onclick(); await at()["hJohn Gloster"].onclick(); assert.deepEqual(sent[1], { do: "physio", name: "John Gloster" });
  assert.ok(!/undefined|NaN/.test(text(page)), text(page));
  console.log("coaches: ok");
})().catch((e) => { console.error(e); process.exit(1); });
