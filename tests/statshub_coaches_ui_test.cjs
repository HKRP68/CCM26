/* A club's coaches as everyone sees them, the reminder on My club, and how money is written. */
const assert = require("node:assert/strict");
const text = (x) => x == null || x === false ? "" : Array.isArray(x) ? x.map(text).join("") : typeof x === "object" ? text(x.kids) : String(x);
const h = (tag, attrs, ...kids) => ({ tag, attrs: attrs || {}, kids });
global.HQ = { pages: {}, h, icon: () => "", more: () => "", DASH: "–", link: (to, attrs, ...kids) => h("a", { ...attrs, to }, ...kids), T: (x) => "/t/1/" + x, section: (title, _more, ...kids) => h("section", null, title, ...kids), empty: h, note: (x) => x, plural: (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}` };
require("../static/statshub/coaches.js");
const { mine, staff } = JSON.parse(require("fs").readFileSync(0, "utf8"));
assert.deepEqual([4e7, 246e4, 1.05e7, -21e5, 0].map(HQ.coaches.money), ["4 Cr", "24.6 lakh", "1.05 Cr", "−21 lakh", "0 lakh"]);
const shown = text(HQ.coaches.show(staff));
assert.ok(shown.includes("Stephen Fleming") && shown.includes("Head Coach") && shown.includes("★★★") && !/undefined|null|NaN/.test(shown), shown);
assert.equal(HQ.coaches.show(null), null); assert.equal(HQ.coaches.reminder({}), null);
assert.ok(text(HQ.coaches.show([])).includes("No coach yet"));
const line = HQ.coaches.reminder({ id: 7, coaches: mine.state });
assert.ok(text(line).includes(mine.state.words) && JSON.stringify(line).includes("/t/1/coaches/7"));
console.log("coaches: ok");
