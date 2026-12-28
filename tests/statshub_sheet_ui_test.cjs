/* The team editor's two rules of its own: what a pair of taps does, and what is ticked off. */
const assert = require("node:assert/strict");
global.HQ = { pages: {}, plural: (n) => n };
require("../static/statshub/sheet.js");
const { board, eleven, five, hurt, bowler, batter } = JSON.parse(require("fs").readFileSync(0, "utf8"));
const { checks, swapped, standing, different } = HQ.sheet, now = { xi: eleven, impact: five }, bad = (x) => checks(board, x).filter(([ok]) => !ok).map(([, words]) => words);
assert.deepEqual(bad(now), []);
const order = swapped(now, ["xi", 0], ["xi", 1]);
assert.deepEqual(order.xi.slice(0, 2), [eleven[1], eleven[0]]); assert.deepEqual(now.xi, eleven);      // the old one is left alone
const at = eleven.indexOf(bowler), to = five.indexOf(batter), fewer = swapped(now, ["impact", to], ["xi", at]);
assert.equal(fewer.xi[at], batter); assert.equal(fewer.impact[to], bowler);
const ill = swapped(now, ["rest", hurt], ["xi", 1]);
assert.equal(ill.xi[1], hurt); assert.ok(bad(ill).some((x) => x.startsWith("Injured: Bat 7")));
assert.equal(swapped(now, ["rest", hurt], ["rest", 1]), now);
const gap = { xi: [null, ...eleven.slice(1)], impact: five };                                           // someone left the squad
assert.ok(bad(gap).includes("10 of 11") && bad(gap).includes("Keeper"));
assert.deepEqual(bad(swapped(gap, ["xi", 0], ["rest", eleven[0]])), []);
assert.ok(bad({ xi: eleven, impact: [...five.slice(1), null] }).includes("Impact 4 of 5"));
// Two teams, each with its own state.
const bare = { ...board, saved: {} }, mine = { ...board, saved: { main: { xi: eleven, impact: five } } }, says = (b, plan, draft, start) => standing(b, plan, draft, start)[1];
assert.equal(says(bare, "main"), "Not saved"); assert.equal(says(mine, "main"), "Saved"); assert.equal(says(mine, "bowl"), "Same as Bat First XI");
assert.equal(says(mine, "main", order, now), "Changes not saved"); assert.equal(says(mine, "main", now, now), "Saved"); assert.equal(says(mine, "bowl", now, now), "Changes not saved");
assert.equal(says({ ...mine, saved: { ...mine.saved, bowl: { problem: "Injured: Bat 1." } } }, "bowl"), "Needs a change");
assert.equal(different(bare, eleven), null); assert.equal(different(mine, eleven), null); assert.ok(different(mine, order.xi).endsWith("the same eleven in another order."));
assert.equal(different(mine, eleven.map((i) => (i === batter || i === bowler ? five.find((x) => x !== batter && x !== bowler) : i))).startsWith("When you bowl first: "), true);
assert.ok(different(mine, gap.xi).startsWith("When you bowl first: an empty place for "));
console.log("team editor: ok");
