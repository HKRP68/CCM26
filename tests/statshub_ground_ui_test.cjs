/* The home pitches everyone sees, and the owner's reminder on My club. */
const assert = require("node:assert/strict");
const text = (x) => x == null || x === false ? "" : Array.isArray(x) ? x.map(text).join("") : typeof x === "object" ? text(x.kids) : String(x);
const h = (tag, attrs, ...kids) => ({ tag, attrs: attrs || {}, kids });
global.HQ = { pages: {}, h, icon: () => "", link: (to, attrs, ...kids) => h("a", { ...attrs, to }, ...kids), T: (x) => "/t/1/" + x, section: (title, _more, ...kids) => h("section", null, title, ...kids), empty: h, note: (x) => x, plural: (n, one, many) => `${n} ${n === 1 ? one : many}` };
require("../static/statshub/ground.js");
const { view, state } = JSON.parse(require("fs").readFileSync(0, "utf8"));
const shown = text(HQ.ground.show(view));
for (const p of view.pitches) assert.ok(shown.includes(`Pitch ${p.slot + 1}${p.type}`) && shown.includes(p.wear + "%") && shown.includes(p.helps), shown);
assert.ok(!/undefined|null|NaN/.test(shown));
assert.equal(HQ.ground.show(null), null); assert.equal(HQ.ground.reminder({}), null); assert.equal(HQ.ground.reminder(null), null);
for (const quiet of ["match", "job", "ok"]) assert.equal(HQ.ground.reminder({ id: 7, ground: { state: quiet, words: "x" } }), null);
assert.ok(JSON.stringify(HQ.ground.reminder({ id: 7, ground: { state: "draft", words: "x" } })).includes("/t/1/pitches"));
const line = HQ.ground.reminder({ id: 7, ground: { ...state, state: "types" } });
assert.ok(text(line).includes(state.words) && JSON.stringify(line).includes("/t/1/ground/7"));
const worn = (wear) => HQ.ground.art({ slot: 0, type: "Dry", wear }).kids.flat().length;
assert.ok(worn(0) === 0 && worn(90) > worn(40));
console.log("home ground: ok");
