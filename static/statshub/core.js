/* Stats HQ: the small pieces every screen is made of. */
(function () {
  "use strict";
  const SVG = "http://www.w3.org/2000/svg";
  const HQ = window.HQ = { pages: {}, tg: null };

  /* ── Elements ──────────────────────────────────────────────────── */
  function fill(node, kids) {
    for (const kid of kids) {
      if (kid == null || kid === false || kid === true) continue;
      if (Array.isArray(kid)) fill(node, kid);
      else node.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
    }
    return node;
  }
  function props(node, given) {
    for (const [name, value] of Object.entries(given || {})) {
      if (value == null || value === false) continue;
      if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
      else if (name === "style") for (const [k, v] of Object.entries(value)) node.style.setProperty(k, v);
      else if (name === "class") node.setAttribute("class", value);
      else node.setAttribute(name, value === true ? "" : value);
    }
    return node;
  }
  const h = (tag, given, ...kids) => fill(props(document.createElement(tag), given), kids);
  const s = (tag, given, ...kids) => fill(props(document.createElementNS(SVG, tag), given), kids);

  const ICONS = {
    shield: "M12 3l8 3v6c0 4.500-3.200 7.600-8 9-4.800-1.400-8-4.500-8-9V6zM9 11.500l2.200 2.300L15.200 9.500", home: "M4 11l8-7 8 7v9h-5v-6H9v6H4z", table: "M4 5h16v14H4zM4 10h16M4 14.5h16M10 10v9",
    matches: "M4 6h16v14H4zM4 10h16M8 3v5M16 3v5", stats: "M5 20V11M12 20V4M19 20v-6",
    media: "M4 5h16v14H4zM4 16l5-5 4 4 3-3 4 4M15.5 9h.01", search: "M10.5 4a6.5 6.5 0 100 13 6.5 6.5 0 000-13zM15.5 15.5L20 20",
    grid: "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z", person: "M12 4a4 4 0 100 8 4 4 0 000-8zM4.500 20c.8-4 3.800-6 7.500-6s6.700 2 7.500 6",
    help: "M12 3a9 9 0 100 18 9 9 0 000-18zM9.6 9.4a2.5 2.5 0 114 2c-.9.7-1.6 1.200-1.600 2.400M12 17h.01",
    down: "M6 9l6 6 6-6", right: "M9 5l7 7-7 7", back: "M15 5l-7 7 7 7", close: "M6 6l12 12M18 6L6 18",
    lock: "M6 11h12v9H6zM8.500 11V8a3.500 3.500 0 0 1 7 0v3", share: "M12 15V4M8 7.500l4-4 4 4M5 12v8h14v-8", swap: "M7 4L3 8l4 4M3 8h14M17 12l4 4-4 4M21 16H7", check: "M5 12.500l4.500 4.500L19 7"
  };
  const icon = (name) => s("svg", { class: "icon", viewBox: "0 0 24 24", "aria-hidden": "true" }, s("path", { d: ICONS[name] }));

  /* ── Figures as text ───────────────────────────────────────────── */
  const DASH = "–";
  const COUNT = new Intl.NumberFormat("en");
  const DECIMALS = { avg: 2, sr: 1, econ: 2, bavg: 2, bsr: 1, bpb: 1, bdp: 1, dtp: 1, wdp: 1, sr_pp: 1, sr_mid: 1, sr_dth: 1, ec_pp: 2, ec_mid: 2, ec_dth: 2, mvp: 0, mvp_bat: 0, mvp_bowl: 0 };
  function show(value, key) {
    if (value == null || value === "") return DASH;
    if (typeof value !== "number") return String(value);
    if (key in DECIMALS) return value.toFixed(DECIMALS[key]);
    return Number.isInteger(value) ? COUNT.format(value) : String(value);
  }
  const signed = (v, places) => (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v || 0).toFixed(places == null ? 3 : places);
  const plural = (n, one, many) => `${COUNT.format(n)} ${n === 1 ? one : many || one + "s"}`;
  const when = (iso) => {
    if (!iso) return "";
    const d = new Date(/[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : iso + "Z"), days = (Date.now() - d) / 864e5;
    if (isNaN(d)) return "";
    if (days >= 0 && days < 1 / 24) return `${Math.max(1, Math.round(days * 1440))} min ago`;
    if (days >= 0 && days < 1) return `${Math.round(days * 24)} h ago`;
    return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: d.getFullYear() === new Date().getFullYear() ? undefined : "numeric" });
  };
  const ordinal = (n) => n + (n % 100 > 10 && n % 100 < 14 ? "th" : { 1: "st", 2: "nd", 3: "rd" }[n % 10] || "th");
  const best = (p, key) => key === "hs" ? (p.hs == null ? DASH : p.hs + (p.hsn ? "*" : "")) : show(p[key], key);

  /* ── Data ──────────────────────────────────────────────────────── */
  const held = new Map(), asking = new Map();
  const FRESH = 20000, USABLE = 6e5, SAVED = /^\/api\/(home|t\/\d+)$/;
  /* What is held is shown at once. If it is more than a moment old it is asked
     for again behind the scenes, and the screen redrawn only if it changed. */
  HQ.used = new Set();
  function get(path, force) {
    HQ.used.add(path);
    const old = held.get(path), age = old ? Date.now() - old.at : Infinity;
    if (old && !force && !old.saved && age < FRESH) return Promise.resolve(old.data);
    if (old && !force && !HQ.refresh && (old.saved || age < USABLE)) {
      old.saved = false;
      ask(path).then((data) => { const now = held.get(path); if ((!now || !now.tag || now.tag !== old.tag) && HQ.changed) HQ.changed(path, data); }, (e) => { if (e.status === 404 && HQ.changed) HQ.changed(path); });
      return Promise.resolve(old.data);
    }
    return ask(path);
  }
  /* A server that is starting again or has too much to do answers 429, 502, 503 or
     504, often with a page that isn't ours. For a screen someone waits for, it is
     asked again for about a minute; what is only fetched ahead is left alone. */
  const BUSY = [429, 502, 503, 504], PAUSES = [1500, 2500, 4000, 6000, 9000, 12000, 12000, 12000];
  function ask(path, ahead) {
    const going = asking.get(path);
    if (going) return ahead || going.patient ? going.answer : going.answer.catch((e) => { if (e.busy) return ask(path); throw e; });
    const mine = { patient: !ahead };
    mine.answer = (ahead ? request(path) : patiently(path)).finally(() => { if (asking.get(path) === mine) asking.delete(path); });
    asking.set(path, mine);
    return mine.answer;
  }
  let waits = 0;
  const wait = (ms) => new Promise((done) => setTimeout(done, ms));
  async function patiently(path) {
    let told = false;
    try {
      for (let tries = 0; ; tries++) {
        try { return await request(path); }
        catch (e) {
          if (!e.busy || tries >= PAUSES.length) throw e;
          if (!told) { told = true; if (!waits++ && HQ.starting) HQ.starting(true); }
          /* A little apart, so that not everyone comes back in the same moment. */
          await wait(Math.max(PAUSES[tries], Math.min(e.after || 0, 20000)) * (0.85 + Math.random() * 0.3));
          if (!HQ.used.has(path)) throw e; /* they went to another screen */
        }
      }
    } finally { if (told && !--waits && HQ.starting) HQ.starting(false); }
  }
  async function request(path) {
    const old = held.get(path);
    const headers = HQ.initData ? { Authorization: "tma " + HQ.initData } : {};
    let response;
    try { response = await fetch(path, { headers: path === "/api/me" ? headers : {} }); }
    catch (e) { if (old) return old.data; throw new Error("No connection. Check your internet and try again."); }
    const data = await response.json().catch(() => null);
    if (!response.ok || !data) {
      const busy = BUSY.includes(response.status) || response.ok;
      if (busy && old) return old.data;
      const error = new Error(busy ? "Stats HQ is starting again or very busy. Wait a minute, then try again." : (data && data.message) || "The figures couldn't be loaded. Try again shortly.");
      error.status = response.status; error.busy = busy; error.after = 1000 * (parseInt(response.headers.get("Retry-After"), 10) || 0);
      if (error.status === 404) forget(path);
      throw error;
    }
    const tag = (response.headers.get("ETag") || "").replace(/^W\//, "");
    held.delete(path);
    held.set(path, { at: Date.now(), data, tag });
    if (held.size > 60) held.delete(held.keys().next().value);
    if (SAVED.test(path) && !(old && old.tag === tag)) save(path, data, tag);
    return data;
  }
  /* The first screen is kept on the phone, so the app opens with it already there. */
  function save(path, data, tag) {
    try {
      const key = path === "/api/home" ? "hq.home" : "hq.tour";
      localStorage.setItem(key, JSON.stringify({ v: HQ.version, path, tag, at: Date.now(), data }));
    } catch (e) { /* no room, or a private window */ }
  }
  function forget(path) {
    held.delete(path);
    try { if ((JSON.parse(localStorage.getItem("hq.tour") || "null") || {}).path === path) localStorage.removeItem("hq.tour"); } catch (e) { /* a private window */ }
  }
  HQ.version = ((document.currentScript || {}).src || "").split("v=")[1] || "";
  for (const key of ["hq.home", "hq.tour"]) {
    try {
      const was = JSON.parse(localStorage.getItem(key) || "null");
      if (!was || was.v !== HQ.version || Date.now() - was.at > 6048e5) continue;
      /* A saved live score isn't one. Without its tag, today's answer is always drawn. */
      if (was.data.live && was.data.live.matches.length) { was.data.live = { matches: [] }; was.tag = ""; }
      held.set(was.path, { at: was.at, data: was.data, tag: was.tag, saved: true });
    } catch (e) { /* not ours, or cut short */ }
  }
  /* Ask for a screen's figures as the finger goes down, before it lifts. */
  const AHEAD = { p: "player", m: "match", team: "team" };
  function ahead(path) {
    const m = /^\/t\/(\d+)(?:\/(\w+)(?:\/(\w+))?)?/.exec(path || "");
    if (!m) return;
    const quiet = (url) => { if (!held.has(url)) ask(url, true).catch(() => {}); };
    quiet("/api/t/" + m[1]);
    if (AHEAD[m[2]] && m[3]) quiet(`/api/t/${m[1]}/${AHEAD[m[2]]}/${m[3]}`);
    if (m[2] === "p" || m[2] === "stats") quiet(`/api/t/${m[1]}/players`);
    if (m[2] === "media") quiet(`/api/t/${m[1]}/media`);
  }
  document.addEventListener("pointerdown", (e) => { const a = e.target.closest && e.target.closest("a[data-go]"); if (a) ahead(a.dataset.go); }, { passive: true });
  const cached = (path) => (held.get(path) || {}).data;

  const store = {
    get(key) { try { return localStorage.getItem("hq." + key); } catch (e) { return null; } },
    set(key, value) { try { localStorage.setItem("hq." + key, value); } catch (e) { /* private window */ } }
  };

  /* ── Links ─────────────────────────────────────────────────────── */
  /* In-app links are real links: they open in a new tab and copy cleanly. */
  function link(path, given, ...kids) {
    return h("a", Object.assign({ href: "/?p=" + encodeURI(path), "data-go": path }, given), ...kids);
  }
  const T = (rest) => `/t/${HQ.tid}${rest ? "/" + rest : ""}`;

  /* ── Pictures ──────────────────────────────────────────────────── */
  const missing = new Set();
  const initials = (name) => String(name || "?").split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase();
  const inkOn = (hex) => {
    const n = parseInt(String(hex || "#0f2a6b").slice(1), 16);
    return ((n >> 16) * 299 + ((n >> 8) & 255) * 587 + (n & 255) * 114) / 1000 > 150 ? "#020320" : "#fff";
  };
  function cover(box, url) {
    if (!url || missing.has(url)) return box;
    const img = h("img", { src: url, alt: "", loading: "lazy", decoding: "async" });
    img.addEventListener("load", () => box.classList.add("has"));
    /* "None" is remembered by the browser; "busy" isn't, so asking once more is cheap. */
    let again = true;
    img.addEventListener("error", () => { if (again) { again = false; return setTimeout(() => { img.src = url; }, 4000); } missing.add(url); img.remove(); });
    box.append(img);
    return box;
  }
  const crest = (team, size) => cover(h("span", { class: "crest " + (size || ""), "aria-hidden": "true",
    style: { "--c": (team && team.colour) || "#0f2a6b", "--ink": inkOn(team && team.colour) } },
    h("b", null, team && team.id ? (team.short || initials(team.name)).slice(0, 3) : "?")), team && team.logo);
  const avatar = (p, size) => cover(h("span", { class: "avatar " + (size || ""), "aria-hidden": "true", style: { "--c": (HQ.teams[p.tid] || {}).colour || "transparent" } },
    h("b", null, initials(p.name))), p.face && p.pid ? `/media/face/${p.pid}${p.tid ? `?t=${p.tid}` : ""}` : null);
  /* Big pictures are drawn on demand; a busy server is asked again. */
  function picture(url, alt, given) {
    const box = h("span", Object.assign({ class: "pic wait" }, given)), img = h("img", { src: url, alt, loading: "lazy", decoding: "async" });
    let tries = 0;
    img.addEventListener("load", () => box.classList.remove("wait"));
    img.addEventListener("error", () => {
      if (tries++ < 2) return setTimeout(() => { img.src = url + (url.includes("?") ? "&" : "?") + "r=" + tries; }, 2500 * tries);
      img.remove(); box.classList.remove("wait"); box.classList.add("none"); box.append("Picture not available");
    });
    box.append(img);
    return box;
  }

  /* ── The scoreboard ────────────────────────────────────────────── */
  /* Hand-hung number plates. `wide` pads with blank hooks, as the real ones do. */
  function plates(text, wide, tone) {
    const chars = String(text == null ? "" : text).split("");
    while (chars.length < (wide || 0)) chars.unshift(" ");
    return h("span", { class: "plates " + (tone || ""), "aria-hidden": "true" }, chars.map((c) => h("i", { class: c === " " ? "bare" : null }, c === " " ? "" : c)));
  }
  function boardRow(team, score, given) {
    given = given || {};
    const text = score ? `${score.r} for ${score.w}` + (score.o ? ` in ${score.o} overs` : "") : "yet to bat";
    const name = h("span", { class: "board-team" }, crest(team, "s"), h("span", null, team.name));
    return h("div", { class: "board-row" + (given.won ? " won" : "") + (given.lost ? " lost" : ""), style: { "--c": team.colour || "transparent" } },
      team.id ? link(T("team/" + team.id), { class: "board-link" }, name) : name,
      h("span", { class: "sr" }, text),
      plates(score ? score.r : "", 3), plates(score ? score.w : "", 2, "red"),
      h("span", { class: "board-overs" }, score && score.o ? score.o : ""));
  }
  const boardHead = () => h("div", { class: "board-row board-head", "aria-hidden": "true" }, h("span", null, ""), h("span", null, "Runs"), h("span", null, "Wkts"), h("span", { class: "board-overs" }, "Overs"));

  /* ── Repeated blocks ───────────────────────────────────────────── */
  const section = (title, more, ...kids) => h("section", { class: "block" },
    h("div", { class: "block-head" }, h("h2", null, title), more || null), ...kids);
  const more = (path, text) => link(path, { class: "more" }, text, icon("right"));
  const empty = (title, text, action) => h("div", { class: "empty" }, h("h2", null, title), text && h("p", null, text), action);
  const note = (...kids) => h("p", { class: "note" }, ...kids);
  function segments(items, current, label) {
    const bar = h("div", { class: "segments", role: "navigation", "aria-label": label || "Views" },
      items.map(([path, text, key]) => link(path, { class: "seg" + (key === current ? " on" : ""), "aria-current": key === current ? "page" : null, "data-same": "1" }, text)));
    requestAnimationFrame(() => { const on = bar.querySelector(".on"); if (on) bar.scrollLeft = on.offsetLeft - bar.clientWidth / 2 + on.offsetWidth / 2; });
    return bar;
  }
  /* Buttons that change something on the page rather than the address. */
  function choice(items, current, pick, label) {
    const box = h("div", { class: "choice", role: "group", "aria-label": label });
    items.forEach(([key, text]) => box.append(h("button", { type: "button", "aria-pressed": String(key === current), onclick: (e) => {
      box.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", "false"));
      e.currentTarget.setAttribute("aria-pressed", "true"); pick(key);
    } }, text)));
    return box;
  }
  const select = (label, items, value, pick) => h("label", { class: "field" }, h("span", null, label),
    h("select", { onchange: (e) => pick(e.target.value) }, items.map((it) => it.group
      ? h("optgroup", { label: it.group }, it.items.map(([v, t]) => h("option", { value: v, selected: String(v) === String(value) }, t)))
      : h("option", { value: it[0], selected: String(it[0]) === String(value) }, it[1]))));

  const personLine = (p, sub) => [avatar(p), h("span", { class: "who" }, h("b", null, p.name), h("small", null, sub == null ? p.team : sub))];
  const person = (p, value, unit, rank, sub) => link(T("p/" + p.key), { class: "row person" },
    rank != null && h("span", { class: "rank" }, rank), personLine(p, sub), h("span", { class: "val" }, h("b", null, value), unit && h("small", null, unit)));
  const RESULT = { W: "Won", L: "Lost", T: "Tied", N: "No result" };
  const form = (list) => h("span", { class: "form" }, (list || []).map((r) => h("i", { class: "f-" + r, title: RESULT[r] || r }, r === "N" ? "–" : r)),
    h("span", { class: "sr" }, (list || []).map((r) => RESULT[r] || r).join(", ")));
  const short = (score) => score ? `${score.r}${score.w >= 10 ? "" : "/" + score.w}` : "";
  const parse = (text) => { const m = /^(\d+)\/(\d+)(?:\s*\(([\d.]+)\))?/.exec(text || ""); return m ? { r: +m[1], w: +m[2], o: m[3] } : null; };
  /* Fixture rows arrive in two shapes; a screen only sees this one. */
  function fixture(f) {
    if (f.t1 && !("match_no" in f)) return f;
    const side = (t, label) => t && t.id ? t : { id: null, name: label || (t && t.name) || "To be decided", short: "TBD" };
    return { id: f.id, match_id: f.match_id, no: f.match_no, round: f.round_no, stage: f.stage, stage_label: f.stage_label, status: f.status, date: f.completed_at,
      t1: side(f.t1 || f.team1, f.slot1_label), t2: side(f.t2 || f.team2, f.slot2_label), s1: parse(f.score1), s2: parse(f.score2), winner: f.winner_team_id,
      result: f.result_text, venue: f.venue, pitch: f.pitch_type, day: f.day_night, home: f.home_team_id, simulated: f.simulated, locked: f.locked, opens: f.opens_at, hot: f.rivalry };
  }
  /* What is still to play: matches that can be played now, then those that open later. */
  const toPlay = (list, id) => { const left = list.map(fixture).filter((f) => f.status !== "completed" && (!id || f.t1.id === id || f.t2.id === id)); return [...left.filter((f) => !f.locked), ...left.filter((f) => f.locked)]; };
  const opening = (f) => f.opens ? `Opens ${new Date(f.opens).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}` : "Not open yet";
  function matchRow(raw, live) {
    const f = fixture(raw), running = live && live.find((m) => m.fixture === f.id);
    const line = (t, score) => h("span", { class: "m-side" + (f.winner && f.winner === t.id ? " won" : ""), style: { "--c": t.colour || "transparent" } }, crest(t, "s"), h("span", { class: "m-name" }, t.name),
      h("b", null, running ? (running.batting_team === t.name ? `${running.runs}/${running.wickets}` : running.first_innings ? short({ r: running.first_innings.runs, w: running.first_innings.wickets }) : "") : short(score)),
      h("small", null, running ? (running.batting_team === t.name ? overs(running.balls, running.balls_per_over) : "") : score && score.o ? score.o : ""));
    const warm = f.stage === "warmup", box = warm ? (...kids) => h("div", { class: "match" }, ...kids) : (...kids) => link(T("m/" + f.id), { class: "match" }, ...kids);
    return box(
      h("span", { class: "m-meta" }, h("span", null, f.stage === "league" ? `Match ${f.no}` : f.stage_label), f.hot && h("em", { class: "hot" }, "🔥 Rivalry"), running || f.status === "live" ? h("em", { class: "live" }, "Live") : null,
        h("span", { class: "m-where" }, f.venue)),
      line(f.t1, f.s1), line(f.t2, f.s2),
      h("span", { class: "m-result" }, (running && running.id || f.match_id) ? h("span", { class: "fixture-game-id" }, `Game #${running && running.id || f.match_id} · `) : null,
        f.status === "completed" ? f.result || "Completed" : running ? chase(running) : f.locked ? [icon("lock"), " ", opening(f)] : [f.pitch && `${f.pitch} pitch`, f.day].filter(Boolean).join(", ") || (warm ? f.status === "live" ? "Being played" : `${f.home === f.t1.id ? f.t1.name : f.t2.name} at home` : "Not played yet")));
  }
  const overs = (balls, per) => `${Math.floor((balls || 0) / (per || 6))}.${(balls || 0) % (per || 6)}`;
  const chase = (m) => m.target ? `${m.batting_team} need ${Math.max(0, m.target - m.runs)} from ${Math.max(0, m.overs * (m.balls_per_over || 6) - m.balls)} balls` : `Run rate ${m.run_rate == null ? DASH : m.run_rate.toFixed(2)}`;
  function liveBoard(m) {
    const team = (name) => Object.values(HQ.teams).find((t) => t.name === name) || { name };
    const first = m.first_innings ? { r: m.first_innings.runs, w: m.first_innings.wickets } : null;
    const now = { r: m.runs, w: m.wickets, o: overs(m.balls, m.balls_per_over) };
    const bats = (m.batting || []).filter((b) => !b.out).slice(0, 2);
    const last = (m.commentary || []).at(-1);
    return h("div", { class: "board live-board" }, h("p", { class: "board-title" }, h("em", { class: "live" }, "Live"), " ", m.id ? `Game #${m.id} · ` : "", chase(m)), boardHead(),
      m.innings > 1 ? [boardRow(team(m.bowling_team), first), boardRow(team(m.batting_team), now)] : [boardRow(team(m.batting_team), now), boardRow(team(m.bowling_team), null)],
      h("div", { class: "board-foot" }, bats.map((b) => h("span", null, b.name, " ", h("b", null, `${b.runs}`), ` (${b.balls})`))),
      last && h("p", { class: "board-ball" }, h("b", null, last.over), " ", last.text),
      m.fixture && HQ.route.name !== "m" && link(T("m/" + m.fixture), { class: "board-more" }, "Follow this match", icon("right")));
  }

  /* A plain table: columns are [label, cell(row), class, title]. */
  const grid = (columns, rows, given) => h("div", { class: "scroll" }, h("table", Object.assign({ class: "grid" }, given),
    h("thead", null, h("tr", null, columns.map((c) => h("th", { scope: "col", class: c[2], title: c[3] }, c[0])))),
    h("tbody", null, rows.map((row) => h("tr", { class: row.$ }, columns.map((c, i) => h(i ? "td" : "th", { class: c[2], scope: i ? null : "row" }, c[1](row))))))));
  /* Every chart carries its numbers as a table too. */
  const asTable = (columns, rows) => h("details", { class: "as-table" }, h("summary", null, "Show as a table"), grid(columns, rows));

  Object.assign(HQ, { h, s, icon, DASH, show, signed, plural, when, ordinal, best, get, ahead, cached, store, link, T, crest, avatar, picture, inkOn, plates, boardRow, boardHead,
    section, more, empty, note, segments, choice, select, person, personLine, form, short, parse, fixture, toPlay, opening, matchRow, overs, chase, liveBoard, grid, asTable, initials, teams: {}, route: {} });
})();
