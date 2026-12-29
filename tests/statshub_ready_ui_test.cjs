/* Draws the Match Ready card from real answers (piped in) with a stand-in for the page. */
const assert = require("node:assert/strict");
const flat = (kids) => kids.flat(Infinity).filter((x) => x != null && x !== false && x !== true);
class Node { constructor(tag, props, kids) { this.tag = tag; this.props = props || {}; this.kids = flat(kids); } }
const h = (tag, props, ...kids) => new Node(tag, props, kids);
const words = (n) => n instanceof Node ? n.kids.map(words).join(" ") : String(n);
const find = (n, test) => n instanceof Node ? [...(test(n) ? [n] : []), ...n.kids.flatMap((k) => find(k, test))] : [];
const { before, after, id } = JSON.parse(require("fs").readFileSync(0, "utf8"));
global.HQ = { h, icon: () => null, pages: {}, T: (x) => "/t/1/" + x, link: (href, props, ...kids) => h("a", { ...props, href }, kids), form: (x) => h("i", null, x.join("")), opening: () => "Opens 1 Jan, 00:00", charts: {} };
require("../static/statshub/club.js");
const { ready } = HQ.club;
assert.equal(ready(null, id), null);
const card = ready(before, id), text = words(card);
for (const part of ["Match Ready", "0 of 3", "Day 1", "🏠 Home", "Watch out for", "Bat First XI", "the bot picks your team"]) assert.ok(text.includes(part), part + " in " + text);
assert.deepEqual(find(card, (n) => n.tag === "a").map((a) => a.props.href), ["xi/", "captain/", "ground/"].map((p) => "/t/1/" + p + id));
assert.match(words(ready({ ...before, open: false }, id)), /Day 1, opens 1 Jan, 00:00/);
const good = ready(after, id);
assert.ok(words(good).includes("You are Match Ready") && !words(good).includes("Captain") && find(good, (n) => n.tag === "a").length === 0);
const away = { ...before.games[0], at: "away", pitch: null, scout: { form: ["W", "L"], man: null, pitches: ["Green", "Dry", "Flat"] } };
assert.match(words(ready({ ...before, games: Array(6).fill(away) }, id)), /✈️ Away.*LW.*Pitch: Green, Dry or Flat.*And 2 more/s);
console.log("ready card: ok");
