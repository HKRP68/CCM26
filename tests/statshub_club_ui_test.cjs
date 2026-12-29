/* Draws the club screens from real answers (piped in) with a stand-in for the page. */
const assert = require("node:assert/strict");
const flat = (kids) => kids.flat(Infinity).filter((x) => x != null && x !== false && x !== true);
class Node { constructor(tag, props, kids) { this.tag = tag; this.props = props || {}; this.kids = flat(kids); } replaceChildren(...kids) { this.kids = flat(kids); } }
const h = (tag, props, ...kids) => new Node(tag, props, kids);
const words = (n) => Array.isArray(n) ? flat(n).map(words).join(" ") : n instanceof Node ? words(n.kids) : String(n);
const find = (n, test) => flat([n]).flatMap((x) => x instanceof Node ? [...(test(x) ? [x] : []), ...find(x.kids, test)] : []);
const { overview: ov, team, id } = JSON.parse(require("fs").readFileSync(0, "utf8"));
const lines = []; let answer = team, prep = null;
global.HQ = { h, icon: () => null, tid: ov.tournament.id, mine: null, news: "on", initData: "x", pages: {}, DASH: "–", teams: Object.fromEntries(ov.teams.map((t) => [t.id, t])),
  T: (x) => `/t/${ov.tournament.id}/${x}`, get: async () => answer, private: async (path) => { assert.equal(path, `/api/me/ready/${ov.tournament.id}/${id}`); return { ready: prep }; }, link: (href, props, ...kids) => h("a", { ...props, href }, kids), crest: () => null, more: (href, text) => h("a", { href }, text),
  section: (title, more, ...kids) => h("section", { title }, h("h2", null, title), more, kids), empty: (...kids) => h("p", null, kids), note: (...kids) => h("p", null, kids), segments: () => null, form: (x) => h("span", null, x.join("")),
  matchRow: (f) => h("a", null, String(f.id || f.no)), fixture: (f) => ({ ...f, no: f.match_no, t1: f.team1, t2: f.team2, home: f.home_team_id, day: f.day_night }), toPlay: (list, id) => list.map(HQ.fixture).filter((f) => f.status !== "completed" && (f.t1.id === id || f.t2.id === id)), opening: () => "Opens 3 Jan, 00:00", ordinal: (n) => n + ".", plural: (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`,
  grid: (cols, rows) => h("table", null, rows.map((r) => cols.map((c) => c[1](r)))), vs: (name, a, b) => h("div", null, name, String(a), String(b)), toast: () => {}, choose: async (x) => x,
  charts: { legend: () => null, lines: (part) => { lines.push(part); return null; } } };
require("../static/statshub/sheet.js"); require("../static/statshub/captain.js"); require("../static/statshub/ground.js"); require("../static/statshub/coaches.js"); require("../static/statshub/club.js");
(async () => {
  const route = { args: [] }, ownPage = () => HQ.pages.club(route, ov);
  assert.equal((await ownPage()).props.class, "sk tall");                      // still asking who this is
  HQ.mine = []; assert.match(words(await ownPage()), /No club here yet/);
  HQ.mine = [{ t: ov.tournament.id, id, name: team.team.name }];
  const page = await ownPage(), text = words(page);
  for (const part of [team.team.name, "Next match", "Team spirit", "Morale", "Unity", "Captain", "Match by match", "What moved it", "Messages are on"]) assert.ok(text.includes(part), part);
  assert.equal(lines[0].series[0].values.length, team.room.path.length + 1);
  assert.equal(lines[0].series[0].values.at(-1), team.room.morale);
  assert.ok(!text.includes("Playing XI"));                                      // teams aren't named ahead here
  assert.ok(!text.includes("Opens 3 Jan"));
  const waits = ov.fixtures.filter((f) => f.status !== "completed"); waits.forEach((f) => { f.locked = true; });
  assert.match(words(await ownPage()), /Next match.*Opens 3 Jan, 00:00/s);      // it is shown before its day opens
  waits.forEach((f) => { f.locked = false; });
  HQ.mine[0].sheet = { state: "fix", words: "Injured: Someone." };
  assert.match(words(await ownPage()), /needs a change.*Injured: Someone/s);
  /* Once the drafts are over, what needs no decision is one line of buttons and no panel. */
  const quiet = (states) => { Object.assign(HQ.mine[0], states); return ownPage().then(words); };
  const over = await quiet({ sheet: { state: "ready" }, captain: { name: "A", words: null }, coaches: { state: "ok", words: "6 coaches." }, ground: { state: "match", words: "On pitch 1." } });
  for (const part of ["Playing XI", "Coaches and money", "Home ground: choose pitch"]) assert.ok(over.includes(part), part);
  assert.ok(!/draft|6 coaches|On pitch 1|XI is set/i.test(over), over);
  const on = await quiet({ coaches: { state: "draft", words: "The coach draft is on." }, ground: { state: "draft", words: "The pitch draft is on." } });
  assert.ok(on.includes("The coach draft") && on.includes("The pitch draft is on") && !on.includes("Coaches and money"));
  assert.match(await quiet({ coaches: { state: "unpaid", words: "You owe 1 Cr." } }), /A coach is angry/);
  /* The Match Ready card says it all at once: no second panel about the same thing, and a draft still has its own. */
  prep = { day: 3, open: true, done: 1, of: 3, ready: false, games: [{ vs: "Someone", at: "home", scout: null }], items: [{ key: "xi", ok: false, name: "Bat First XI", words: "Not saved.", go: "xi" }, { key: "coaches", ok: false, name: "Coaches", words: "You owe 1 Cr.", go: "coaches" }] };
  const carded = await quiet({ sheet: { state: "none" }, captain: { name: null, words: "No captain." }, ground: { state: "types", words: "Choose the types." } });
  assert.ok(carded.includes("1 of 3") && carded.includes("You owe 1 Cr.") && !/A coach is angry|Name your Playing XI|Name your captain|Choose your home pitches/.test(carded), carded);
  assert.ok((await quiet({ ground: { state: "draft", words: "The pitch draft is on." } })).includes("The pitch draft is on"));
  prep = null;
  for (const key of ["sheet", "captain", "coaches", "ground"]) delete HQ.mine[0][key];
  const button = find(page, (n) => n.tag === "button")[0], press = (now) => button.props.onclick({ currentTarget: {} });
  await press(); assert.equal(HQ.news, "off"); assert.ok(words(page).includes("Messages are off"));
  route.args = [String(ov.teams.find((t) => t.id !== id).id)];                 // someone else's club has no switch
  assert.ok(!words(await ownPage()).includes("Messages are"));
  const rooms = words(HQ.club.rooms(ov)); for (const t of ov.teams) assert.ok(rooms.includes(t.name), t.name);
  answer = { ...team, room: null }; route.args = [];
  assert.match(words(await ownPage()), /not used in this tournament/);
  console.log("club screens: ok");
})().catch((err) => { console.error(err); process.exit(1); });
