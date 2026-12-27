/* The team editor's two rules of its own: what a pair of taps does, and what is ticked off. */
const assert = require("node:assert/strict");
global.HQ = { pages: {}, plural: (n) => n };
require("../static/statshub/sheet.js");
const { board, eleven, five, hurt, bowler, batter } = JSON.parse(require("fs").readFileSync(0, "utf8"));
const { checks, swapped } = HQ.sheet, now = { xi: eleven, impact: five }, bad = (x) => checks(board, x).filter(([ok]) => !ok).map(([, words]) => words);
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
console.log("team editor: ok");
