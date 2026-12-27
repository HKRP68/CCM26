/* The Mini App against a server that is starting again: asks again by itself, and never for what is only fetched ahead. */
const assert = require("node:assert/strict");
const heard = {}, shown = [];
global.window = global;
global.document = { addEventListener: (name, act) => { heard[name] = act; }, currentScript: null };
global.localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
const real = setTimeout, waits = [];
global.setTimeout = (act, ms) => { waits.push(ms); return real(act, 0); };
let answers = [], asked = [];
const page = (status, data, headers) => ({ ok: status < 400, status, headers: { get: (k) => (headers || {})[k] || null }, json: async () => { if (data === undefined) throw new SyntaxError("not JSON"); return data; } });
global.fetch = async (path) => { asked.push(path); const next = answers.length > 1 ? answers.shift() : answers[0]; if (next instanceof Error) throw next; return next; };
require("../static/statshub/core.js");
HQ.starting = (on) => shown.push(on);
const fresh = (...given) => { answers = given; asked = []; waits.length = 0; shown.length = 0; };
const settle = () => new Promise((done) => real(done, 20));
(async () => {
  fresh(page(503), page(429), page(502), page(200, { a: 1 }));                  // empty, then two pages that aren't ours
  assert.deepEqual(await HQ.get("/api/a"), { a: 1 });
  assert.equal(asked.length, 4); assert.deepEqual(shown, [true, false]);
  assert.ok(waits[0] >= 1200 && waits[2] > waits[0]);

  fresh(page(503, undefined, { "Retry-After": "7" }), page(200, { b: 1 }));     // as long as it is asked to wait
  await HQ.get("/api/b"); assert.ok(waits[0] >= 5900 && waits[0] <= 9200);

  fresh(page(503));                                                             // it stays away: a minute, then the truth
  await assert.rejects(HQ.get("/api/c"), /starting again or very busy/);
  assert.equal(asked.length, 9); assert.ok(waits.reduce((x, y) => x + y) > 45000); assert.deepEqual(shown, [true, false]);

  for (const status of [500, 404, 400]) {                                       // our own answers aren't asked for again
    fresh(page(status, { message: "Said by us" }));
    await assert.rejects(HQ.get("/api/d" + status), (e) => e.status === status && e.message === "Said by us");
    assert.equal(asked.length, 1); assert.deepEqual(shown, []);
  }

  fresh(page(503));                                                             // figures already here stay on the screen
  assert.deepEqual(await HQ.get("/api/a", true), { a: 1 }); assert.equal(asked.length, 1); assert.deepEqual(shown, []);

  fresh(page(503)); HQ.ahead("/t/5/p/x"); await settle();                       // fetched ahead: once each
  assert.deepEqual(asked.sort(), ["/api/t/5", "/api/t/5/player/x", "/api/t/5/players"]); assert.deepEqual(shown, []);

  fresh(page(503), page(200, { e: 1 })); HQ.ahead("/t/6");                       // ... and then opened while that is under way
  assert.deepEqual(await HQ.get("/api/t/6"), { e: 1 }); assert.equal(asked.length, 2);

  fresh(page(503)); const left = HQ.get("/api/f"); HQ.used.clear();             // they went to another screen
  await assert.rejects(left); assert.equal(asked.length, 1); assert.deepEqual(shown, [true, false]);

  fresh(page(503), page(200, { g: 1 }));                                        // two parts of a screen, one question
  assert.deepEqual(await Promise.all([HQ.get("/api/g"), HQ.get("/api/g")]), [{ g: 1 }, { g: 1 }]); assert.equal(asked.length, 2);
  console.log("busy server: ok");
})().catch((err) => { console.error(err); process.exit(1); });
