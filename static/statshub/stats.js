/* Stats HQ: leaderboards, every player, teams, compare, lab, records and grounds. */
(function () {
  "use strict";
  const { h, icon, show, signed, plural, when, link, T, crest, avatar, section, more, empty, note, segments, choice, select, person, grid, asTable, get, pages, best } = HQ;
  const C = HQ.charts;
  const api = (rest) => `/api/t/${HQ.tid}/${rest}`;
  const VIEWS = [["", "Leaders"], ["seasons", "League Seasons"], ["players", "All players"], ["compare", "Compare"], ["filter", "Filters"], ["teams", "Teams"], ["records", "Records"], ["grounds", "Grounds"], ["lab", "Lab"]];
  const bar = (key) => segments(VIEWS.map(([k, t]) => [T("stats" + (k ? "/" + k : "")), t, k]), key, "Stats views");

  /* Who is ranked for a stat: the same limits as the bot's own lists. */
  function counts(d, p, metric) {
    const v = p[metric.key];
    if (v == null || v === "") return false;
    if (["bf"].includes(metric.key)) return p.w > 0;
    if (metric.needs === "bat") return p.b >= d.min_bat;
    if (metric.needs === "bowl") return p.bb >= d.min_bowl;
    if (metric.needs === "out") return p.out > 0;
    if (metric.needs === "wkt") return p.w > 0;
    if (metric.needs) return p[metric.needs] >= d.min_phase;
    return v !== 0;
  }
  const needText = (d, metric) => metric.needs === "bat" ? `Minimum ${d.min_bat} balls faced.` : metric.needs === "bowl" ? `Minimum ${d.min_bowl} balls bowled.` : metric.needs === "wkt" ? "Players with at least one wicket." : metric.needs === "out" ? "Players dismissed at least once." : metric.needs ? `Minimum ${d.min_phase} balls in that part of the innings. Uses matches with a ball-by-ball record: ${d.recorded} of ${d.matches}.` : "";
  const TIE = { r: ["s6"], w: ["rc", -1], bf: null };
  function ranked(d, metric) {
    const key = metric.key === "bf" ? "bfv" : metric.key, way = metric.better < 0 ? 1 : -1, tie = TIE[metric.key];
    return d.players.filter((p) => counts(d, p, metric)).sort((a, b) => way * (a[key] - b[key]) || (tie ? (tie[1] || 1) * (b[tie[0]] - a[tie[0]]) : 0) || b.mvp - a.mvp);
  }
  /* Level players share a place. */
  function places(rows, key) { let at = 0; return rows.map((p, i) => { if (!i || p[key] !== rows[i - 1][key]) at = i + 1; return at; }); }
  const reason = (p, key) => {
    if (key === "sr" || key.startsWith("sr_")) { const part = key.slice(3); return part ? `${p["r_" + part]} off ${p["b_" + part]}` : `${p.r} off ${p.b}`; }
    if (key.startsWith("ec_")) return `${p["wr_" + key.slice(3)]} runs, ${p["wk_" + key.slice(3)]} wkts`;
    if (["econ", "bavg", "bsr", "wdp"].includes(key)) return `${p.w} for ${p.rc}`;
    if (["avg", "bdp", "bpb", "dtp"].includes(key)) return plural(p.r, "run");
    if (["r", "hs", "f50", "f100", "s4", "s6"].includes(key)) return plural(p.bi, "innings", "innings");
    if (["w", "bf", "w3", "w5", "ht"].includes(key)) return plural(p.wi, "innings", "innings");
    return plural(p.m, "match", "matches");
  };
  HQ.ranked = ranked; HQ.places = places;

  const CARDS = [["Batting", ["r", "hs", "avg", "sr", "s6", "s4", "f50", "f100"]], ["Bowling", ["w", "bf", "econ", "bavg", "bsr", "wdp", "w3", "w5"]], ["Impact and fielding", ["mvp", "potm", "ct", "st", "ro"]], ["Parts of the innings", ["sr_pp", "sr_mid", "sr_dth", "ec_pp", "ec_mid", "ec_dth"]]];

  pages.stats = async (route, ov) => {
    const [view, a, b] = route.args;
    if (view === "teams") return [bar("teams"), teams(ov)];
    if (view === "grounds") return [bar("grounds"), grounds(ov)];
    if (view === "records") return records(route);
    if (view === "seasons") return seasons(a, b);
    if (view === "filter") { const body = await filtered(ov, route.args.slice(1)); return [bar("filter"), body]; }
    const d = await get(api("players"));
    d.by = d.by || Object.fromEntries(d.players.map((p) => [p.key, p])); d.metric = d.metric || Object.fromEntries(d.metrics.map((m) => [m.key, m]));
    if (!d.players.length) return [bar(view === "board" ? "" : view || ""), empty("No stats yet", "They appear after the first finished match.")];
    if (view === "board" && d.metric[a]) return board(d, d.metric[a]);
    if (view === "players") return [bar("players"), everyone(d, ov)];
    if (view === "compare") return [bar("compare"), await compare(d, ov, a, b)];
    if (view === "lab") return [bar("lab"), lab(d, ov, a, b)];
    let group = 0;
    const box = h("div");
    const draw = () => box.replaceChildren(h("div", { class: "boards" }, CARDS[group][1].map((key) => {
      const m = d.metric[key], rows = m && ranked(d, m);
      if (!rows || !rows.length) return null;
      const place = places(rows, key === "bf" ? "bfv" : key);
      return h("section", null, h("div", { class: "block-head" }, h("h2", null, m.label), more(T("stats/board/" + key), "All")), h("div", { class: "list" }, rows.slice(0, 3).map((p, i) => person(p, best(p, key), m.unit, place[i], `${p.team}, ${reason(p, key)}`))));
    }).filter(Boolean)));
    draw();
    return [bar(""), h("div", { style: { "margin-bottom": "18px" } }, choice(CARDS.map((c, i) => [i, c[0]]), 0, (i) => { group = i; draw(); }, "Kind of stat")), box];
  };

  function board(d, metric) {
    const key = metric.key, rows = ranked(d, metric), place = places(rows, key === "bf" ? "bfv" : key), groups = [...new Set(d.metrics.map((m) => m.group))];
    let shown = 50;
    const list = h("div", { class: "list" }), rest = h("div", { class: "actions" });
    const draw = () => { list.replaceChildren(...rows.slice(0, shown).map((p, i) => person(p, best(p, key), metric.unit, place[i], `${p.team}, ${reason(p, key)}`))); rest.replaceChildren(rows.length > shown ? h("button", { class: "btn soft", type: "button", onclick: () => { shown += 100; draw(); } }, `Show more of ${rows.length}`) : ""); };
    draw();
    const mine = rows.findIndex((p) => (HQ.mine || []).some((m) => m.id === p.tid));
    return [bar(""), h("h1", null, metric.label), h("div", { class: "filters", style: { "margin-top": "14px" } }, select("Another list", groups.map((g) => ({ group: g, items: d.metrics.filter((m) => m.group === g).map((m) => [m.key, m.label]) })), key, (v) => HQ.go(T("stats/board/" + v), { same: true }))),
      rows.length ? [list, rest, needText(d, metric) && note(needText(d, metric)), mine > 9 && note(`Your best: ${rows[mine].name}, ${HQ.ordinal(place[mine])}.`)] : empty("Nobody on this list yet", needText(d, metric))];
  }

  /* ── Every player, any column ──────────────────────────────────── */
  const SETS = { Batting: ["m", "bi", "r", "hs", "avg", "sr", "f50", "f100", "s4", "s6", "dtp", "bdp"], Bowling: ["m", "wi", "w", "bf", "econ", "bavg", "bsr", "w3", "w5", "wdp", "rc"], Impact: ["m", "mvp", "mvp_bat", "mvp_bowl", "potm", "ct", "st", "ro"], Phases: ["sr_pp", "sr_mid", "sr_dth", "ec_pp", "ec_mid", "ec_dth"] };
  const HEADS = { m: "Mat", bi: "Inns", r: "Runs", hs: "HS", avg: "Avg", sr: "SR", f50: "50s", f100: "100s", s4: "4s", s6: "6s", dtp: "Dot %", bdp: "Bdry %", wi: "Inns", w: "Wkts", bf: "Best", econ: "Econ", bavg: "Avg", bsr: "SR", w3: "3w", w5: "5w", wdp: "Dot %", rc: "Runs", mvp: "MVP", mvp_bat: "Bat", mvp_bowl: "Bowl", potm: "POTM", ct: "Ct", st: "St", ro: "RO", sr_pp: "PP SR", sr_mid: "Mid SR", sr_dth: "Death SR", ec_pp: "PP econ", ec_mid: "Mid econ", ec_dth: "Death econ" };
  const look = { set: "Batting", team: "", role: "", text: "", key: "r", up: false };
  function everyone(d, ov) {
    if (look.team && !HQ.teams[look.team]) look.team = "";
    const out = h("div"), roles = [...new Set(d.players.map((p) => p.role).filter(Boolean))].sort();
    let shown = 60;
    const draw = () => {
      const cols = SETS[look.set], field = look.key === "bf" ? "bfv" : look.key, needle = look.text.trim().toLowerCase();
      const rows = d.players.filter((p) => (!look.team || p.tid === +look.team) && (!look.role || p.role === look.role) && (!needle || p.name.toLowerCase().includes(needle)));
      rows.sort((a, b) => a[field] == null ? 1 : b[field] == null ? -1 : (look.up ? 1 : -1) * (a[field] - b[field]) || b.mvp - a.mvp);
      const heads = cols.map((key) => [h("button", { type: "button", onclick: () => { look.up = look.key === key ? !look.up : d.metric[key].better < 0; look.key = key; draw(); } }, HEADS[key], look.key === key ? (look.up ? " ↑" : " ↓") : ""), (p) => best(p, key), null, d.metric[key].label]);
      const table = grid([["Player", (p) => link(T("p/" + p.key), { class: "cell" }, avatar(p, "s"), h("span", { style: { "max-width": "36vw" } }, p.name, h("small", null, (HQ.teams[p.tid] || {}).short || p.team)))], ...heads], rows.slice(0, shown));
      table.querySelectorAll("thead th").forEach((th, i) => { if (i && cols[i - 1] === look.key) th.setAttribute("aria-sort", look.up ? "ascending" : "descending"); });
      const old = out.querySelector(".scroll"), left = old ? old.scrollLeft : 0;
      out.replaceChildren(rows.length ? table : empty("No players match", "Clear a filter or try another name."), h("div", { class: "actions" }, h("span", { class: "muted", style: { flex: 1 } }, plural(rows.length, "player")), rows.length > shown && h("button", { type: "button", class: "btn soft", onclick: () => { shown += 200; draw(); } }, "Show more")));
      if (rows.length) table.scrollLeft = left;
    };
    draw();
    return [h("div", { class: "filters" }, h("label", { class: "field" }, h("span", null, "Name"), h("input", { type: "search", value: look.text, placeholder: "Find a player", oninput: (e) => { look.text = e.target.value; draw(); } })),
      select("Team", [["", "All teams"], ...ov.teams.map((t) => [t.id, t.name])], look.team, (v) => { look.team = v; draw(); }), roles.length > 1 && select("Role", [["", "All roles"], ...roles.map((r) => [r, r])], look.role, (v) => { look.role = v; draw(); })),
      h("div", { style: { "margin-bottom": "12px" } }, choice(Object.keys(SETS).map((k) => [k, k]), look.set, (k) => { look.set = k; look.key = { Batting: "r", Bowling: "w", Impact: "mvp", Phases: "sr_pp" }[k]; look.up = false; draw(); }, "Columns")), out, note("Tap a column to sort by it. This list has no minimums, so short samples can top a rate.")];
  }

  /* ── Teams side by side ────────────────────────────────────────── */
  function teams(ov) {
    const rows = ov.table, tr = ov.trends;
    if (!rows.length) return empty("No team stats yet", "They appear after the first finished match.");
    return [h("div", { class: "list" }, ov.teams.slice().sort((a, b) => (b.points - a.points) || (b.won - a.won)).map((t) => link(T("team/" + t.id), { class: "row" }, crest(t), h("span", { class: "who" }, h("b", null, t.name), h("small", null, t.manager ? `Run by ${t.manager}` : t.stadium || "")), h("span", { class: "val" }, h("b", null, `${t.won}/${t.played}`), h("small", null, "won"))))),
      ov.teams.length > 1 && section("Head to head", null, h("div", { class: "panel" }, rivalPicker(ov))),
      tr && tr.m > 0 && h("p", { class: "note" }, `Teams average ${tr.first} batting first in this tournament.`)];
  }
  function rivalPicker(ov) {
    const box = h("div"), order = ov.teams.slice().sort((a, b) => b.points - a.points);
    let l = order[0].id, r = order[1].id;
    const draw = async () => {
      if (+l === +r) return box.replaceChildren(note("Pick two different teams."));
      const a = HQ.teams[l], b = HQ.teams[r], mark = [l, r].join();
      try {
        const v = await get(api(`rivalry?a=${l}&b=${r}`));
        if (mark !== [l, r].join()) return;
        if (!v.total) return box.replaceChildren(note("These two haven't met yet."));
        box.replaceChildren(h("div", { class: "versus", style: { margin: "14px 0" } }, vs("Wins", v.tally.l, v.tally.r), vs("Average score", v.average.l, v.average.r), vs("Highest score", v.high.l, v.high.r)),
          h("ul", null, v.meetings.slice(0, 8).map((m) => h("li", { style: { padding: "8px 0", "border-top": "1px solid var(--line)" } }, link(`/t/${m.t}/m/${m.match}`, null, h("b", null, m.result || "Completed"), h("small", { class: "muted", style: { display: "block" } }, `${a.short} ${m.l || HQ.DASH}, ${b.short} ${m.r || HQ.DASH}. ${m.tournament}, ${when(m.date)}`))))),
          note("Counts every tournament where these two teams have met."));
      } catch (e) { box.replaceChildren(note(e.message)); }
    };
    draw();
    const list = order.map((t) => [t.id, t.name]);
    return [h("div", { class: "filters" }, select("Team", list, l, (v) => { l = v; draw(); }), select("Against", list, r, (v) => { r = v; draw(); })), box];
  }

  /* ── Compare two players ───────────────────────────────────────── */
  function vs(label, a, b, better, key) {
    const x = typeof a === "number" ? a : 0, y = typeof b === "number" ? b : 0, top = Math.max(Math.abs(x), Math.abs(y)) || 1, way = better == null ? 1 : better;
    const win = a == null || b == null || a === b || !way ? 0 : (way > 0 ? a > b : a < b) ? 1 : 2;
    return h("div", { class: "vs" }, h("b", { class: win === 1 ? "up" : null }, show(a, key)), h("div", null, h("small", null, label), h("div", { class: "duo" }, h("span", null, h("i", { style: { width: (Math.abs(x) / top) * 100 + "%" } })), h("span", null, h("i", { style: { width: (Math.abs(y) / top) * 100 + "%" } })))), h("b", { class: win === 2 ? "up" : null }, show(b, key)));
  }
  HQ.vs = vs;
  async function compare(d, ov, a, b) {
    const top = d.players.slice().sort((x, y) => y.mvp - x.mvp), one = d.by[a] || top[0], two = d.by[b] && b !== one.key ? d.by[b] : top.find((p) => p.key !== one.key);
    if (!two) return empty("Two players are needed", "Come back after the first finished match.");
    const groups = ov.teams.map((t) => ({ group: t.name, items: d.players.filter((p) => p.tid === t.id).sort((x, y) => x.name.localeCompare(y.name)).map((p) => [p.key, p.name]) })).filter((g) => g.items.length);
    const go = (x, y) => HQ.go(T(`stats/compare/${x}/${y}`), { same: true, replace: true });
    const face = (p, n) => link(T("p/" + p.key), { style: { display: "grid", "justify-items": "center", "text-align": "center", gap: "4px" } }, avatar(p, "l"), h("b", null, p.name), h("small", { class: "muted" }, p.team));
    const line = (key) => { const m = d.metric[key]; return one[key] || two[key] ? vs(m.label, one[key], two[key], m.better, key) : null; };
    const block = (title, keys) => { const rows = keys.map(line).filter(Boolean); return rows.length > 0 && h("div", { class: "panel" }, h("h3", null, title), h("div", { class: "versus" }, rows)); };
    const duel = await get(api(`duel?a=${one.key}&b=${two.key}`)).catch(() => null);
    return [h("div", { class: "filters" }, select("First player", groups, one.key, (v) => go(v, two.key)), select("Second player", groups, two.key, (v) => go(one.key, v))),
      h("div", { class: "panel", style: { display: "grid", "grid-template-columns": "1fr 1fr", gap: "12px" } }, face(one), face(two)),
      C && h("div", { style: { margin: "14px 0 0" } }, C.legend([[one.name, 1], [two.name, 2]])),
      duel && duel.duels.map((x) => { const bat = d.by[x.batter], bowl = d.by[x.bowler]; return h("div", { class: "panel" }, h("h3", null, `${bat.name} facing ${bowl.name}`), h("div", { class: "pair" }, [["Runs", x.r], ["Balls", x.b], ["Out", x.w], ["Strike rate", show(x.sr, "sr")], ["Dot balls", x.dots], ["Fours, sixes", `${x.s4}, ${x.s6}`]].map(([k, v]) => h("div", null, h("b", null, v), h("small", null, k))))); }),
      block("Overall", ["mvp", "m", "potm"]), block("Batting", ["r", "avg", "sr", "f50", "f100", "s4", "s6", "bdp", "dtp"]), block("Bowling", ["w", "econ", "bavg", "bsr", "wdp"]), block("Fielding", ["ct", "st", "ro"]),
      note("The brighter number is the better one. For economy, bowling average and dot balls faced, lower is better.")];
  }

  /* ── Lab: any stat against any other ───────────────────────────── */
  const IDEAS = [["avg", "sr", "Who scores big and quickly?"], ["econ", "bsr", "Who keeps it tight and takes wickets?"], ["dtp", "bdp", "Who hides dot balls with boundaries?"], ["mvp_bat", "mvp_bowl", "Who does both jobs?"]];
  let labTeam = "";
  function lab(d, ov, x, y) {
    const mx = d.metric[x] || d.metric.avg, my = d.metric[y] || d.metric.sr, skip = new Set(["bf"]);
    const rows = d.players.filter((p) => typeof p[mx.key] === "number" && typeof p[my.key] === "number" && (!mx.needs || counts(d, p, mx)) && (!my.needs || counts(d, p, my)) && (mx.needs || my.needs || p[mx.key] || p[my.key]));
    const go = (a, b) => HQ.go(T(`stats/lab/${a}/${b}`), { same: true, replace: true });
    const items = [...new Set(d.metrics.map((m) => m.group))].map((g) => ({ group: g, items: d.metrics.filter((m) => m.group === g && !skip.has(m.key)).map((m) => [m.key, m.label]) }));
    const box = h("div", { class: "panel" });
    if (labTeam && !HQ.teams[labTeam]) labTeam = "";
    const draw = () => {
      const z = (key) => { const v = rows.map((p) => p[key]), mean = v.reduce((s, q) => s + q, 0) / v.length, sd = Math.sqrt(v.reduce((s, q) => s + (q - mean) ** 2, 0) / v.length) || 1; return (q) => (q - mean) / sd; };
      if (rows.length < 3) return box.replaceChildren(empty("Not enough players yet", "This chart needs at least three who qualify for both stats."));
      const zx = z(mx.key), zy = z(my.key);
      box.replaceChildren(labTeam ? C.legend([[HQ.teams[labTeam].name, 1, true], ["Everyone else", "m", true]]) : "", C.scatter(rows.map((p) => ({ key: p.key, name: p.name, last: p.name.split(" ").at(-1), x: p[mx.key], y: p[my.key], on: labTeam ? p.tid === +labTeam : true, edge: Math.hypot(zx(p[mx.key]), zy(p[my.key])), lines: [p.team, `${mx.label}: ${best(p, mx.key)}`, `${my.label}: ${best(p, my.key)}`] })), { xLabel: mx.label, yLabel: my.label, open: (p) => HQ.go(T("p/" + p.key)) }));
    };
    draw();
    const needs = [...new Set([needText(d, mx), needText(d, my)].filter(Boolean))].join(" ");
    return [h("div", { class: "filters" }, select("Up the side", items, my.key, (v) => go(mx.key, v)), select("Along the bottom", items, mx.key, (v) => go(v, my.key)), select("Pick out a team", [["", "Nobody"], ...ov.teams.map((t) => [t.id, t.name])], labTeam, (v) => { labTeam = v; draw(); })),
      h("h2", { style: { "margin-bottom": "8px" } }, `${my.label} up, ${mx.label.toLowerCase()} along`), box, needs && note(needs),
      rows.length > 2 && asTable([["Player", (p) => link(T("p/" + p.key), null, p.name)], [mx.label, (p) => best(p, mx.key)], [my.label, (p) => best(p, my.key)]], rows.slice().sort((a, b) => b[my.key] - a[my.key])),
      section("Questions to ask", null, h("div", { class: "list" }, IDEAS.map(([a, b, text]) => link(T(`stats/lab/${a}/${b}`), { class: "row", "data-same": "1" }, h("span", { class: "who" }, h("b", null, text), h("small", null, `${d.metric[b].label} against ${d.metric[a].label.toLowerCase()}`)), icon("right")))))];
  }

  /* ── Seasons ───────────────────────────────────────────────────── */
  const SEASON_ROWS = [["Champions", (s) => prize(s.champion), "Winner"], ["Runners-up", (s) => prize(s.runner_up)], ["Orange Cap", (s) => prize(s.orange_cap)], ["Purple Cap", (s) => prize(s.purple_cap)], ["MVP", (s) => prize(s.mvp)],
    ["Players", (s) => show(s.players)], ["Runs", (s) => show(s.r)], ["Wickets", (s) => show(s.w)], ["Sixes", (s) => show(s.s6)], ["Fours", (s) => show(s.s4)], ["Fifties", (s) => show(s.f50)], ["Hundreds", (s) => show(s.f100)], ["Highest score", (s) => show(s.hs)], ["Strike rate", (s) => show(s.sr, "sr")], ["Economy", (s) => show(s.econ, "econ")]];
  const prize = (x) => x && (x.player || x.team) ? h("span", null, x.player || x.team, x.player && x.value ? h("small", { class: "muted", style: { display: "block" } }, x.value) : null) : HQ.DASH;
  const label = (s) => s.no ? "Season " + s.no : s.name;
  const row = (href, ...kids) => href ? link(href, { class: "row" }, ...kids) : h("div", { class: "row" }, ...kids);
  const value = (v, unit) => h("span", { class: "val" }, h("b", null, v), unit && h("small", null, unit));
  const SEASON_VIEWS = [["", "Seasons"], ["players", "Players"], ["teams", "Teams"], ["captains", "Captains"], ["compare", "Compare"]];
  /* Competitions the admins set up come first; the rest group tournaments that aren't in one. */
  const books = (scopes) => { const ours = scopes.filter((s) => s.series), rest = scopes.filter((s) => !s.series), it = (s) => [s.key, s.label]; return ours.length && rest.length ? [{ group: "League Seasons", items: ours.map(it) }, { group: "Other tournaments", items: rest.map(it) }] : scopes.map(it); };
  async function seasons(scope, view) {
    const d = await get("/api/seasons?" + (scope ? "scope=" + scope : "t=" + HQ.tid)), base = `stats/seasons/${d.scope}`;
    if (!d.seasons.length) return [bar("seasons"), empty("No seasons yet", "Each tournament becomes a season here once a match has been played.")];
    const views = SEASON_VIEWS.filter(([k]) => d.series || (k !== "teams" && k !== "captains"));
    const top = [bar("seasons"), h("div", { class: "filters" }, d.scopes.length > 1 && select("Competition", books(d.scopes), d.scope, (v) => HQ.go(T("stats/seasons/" + v), { same: true }))), h("div", { style: { "margin-bottom": "14px" } }, choice(views, view || "", (v) => HQ.go(T(base + (v ? "/" + v : "")), { same: true }), "What to show"))];
    if (view === "players") return [top, careers(await get(`/api/seasons/${d.scope}/players`), d)];
    if (view === "teams" && d.series) return [top, franchises(await get(`/api/seasons/${d.scope}/history`))];
    if (view === "captains" && d.series) return [top, captains(await get(`/api/seasons/${d.scope}/history`))];
    if (view === "compare") {
      const pool = d.seasons.filter((s) => s.players || s.champion);
      if (!pool.length) return [top, empty("Nothing to compare yet", "Two seasons can be compared once they have results.")];
      let left = pool[0], right = pool[1] || pool[0];
      const box = h("div"), draw = () => box.replaceChildren(grid([["", (r) => r[0]], [label(left), (r) => r[1](left), "l"], [label(right), (r) => r[1](right), "l"]], SEASON_ROWS.filter((r, i) => i < 5 || left.players || right.players)));
      const items = pool.map((s, i) => [i, label(s)]); draw();
      return [top, h("div", { class: "filters" }, select("First", items, 0, (i) => { left = pool[i]; draw(); }), select("Second", items, pool[1] ? 1 : 0, (i) => { right = pool[i]; draw(); })), box, pool.length < 2 && note("There is one season with results so far. The next one appears here by itself.")];
    }
    const board = (s, title, rows, unit) => rows.length > 0 && h("section", null, h("div", { class: "block-head" }, h("h3", null, title)), h("div", { class: "list" }, rows.map((p, i) => row(s.t && p.key && `/t/${s.t}/p/${p.key}`, h("span", { class: "rank" }, i + 1), h("span", { class: "who" }, h("b", null, p.name), h("small", null, p.team)), value(show(p.v), unit)))));
    const open = Math.max(0, d.seasons.findIndex((s) => s.players || s.champion));
    const card = (s, i) => h("details", { class: "season", open: i === open },
      h("summary", null, h("span", { class: "who" }, h("b", null, label(s)), h("small", null, [s.name !== label(s) && s.name, s.done ? when(s.ended) : s.stage].filter(Boolean).join(", "))), h("span", { class: "won" }, s.champion ? [h("small", null, "Champions"), h("b", null, s.champion.team || s.champion.player)] : s.live ? h("b", null, "Live") : null)),
      s.players > 0 && h("div", { class: "tiles" }, [["Runs", show(s.r)], ["Wickets", show(s.w)], ["Sixes", show(s.s6)], ["Fifties", show(s.f50)], ["Hundreds", show(s.f100)], ["Highest score", show(s.hs)]].map(([k, v]) => h("div", { class: "tile" }, h("small", null, k), h("b", null, v)))),
      h("dl", { class: "prizes" }, [["Runners-up", s.runner_up], ["Orange Cap", s.orange_cap], ["Purple Cap", s.purple_cap], ["MVP", s.mvp], ...s.others.map((x) => [x.label, x])].filter((x) => x[1]).map(([k, x]) => h("div", null, h("dt", null, k), h("dd", null, x.player || x.team, x.player && h("small", null, [x.team, x.value].filter(Boolean).join(", ")))))),
      s.xi.length > 0 && h("p", { class: "note" }, h("b", null, "Team of the season: "), s.xi.join(", ")),
      h("div", { class: "boards" }, board(s, "Most runs", s.runs, "runs"), board(s, "Most wickets", s.wickets, "wkts"), board(s, "Most sixes", s.sixes, "sixes")),
      h("div", { class: "actions" }, s.t ? link("/t/" + s.t, { class: "btn soft" }, "Open this season") : h("small", { class: "muted" }, s.players ? "Kept from a deleted tournament: totals only." : s.done ? "Recorded by hand: no player figures." : `${s.stage}. Figures appear after the first match.`)));
    return [top, h("div", { class: "seasons" }, d.seasons.map(card)),
      d.titles.length > 0 && section("Most titles", null, h("div", { class: "list" }, d.titles.map((t, i) => h("div", { class: "row" }, h("span", { class: "rank" }, i + 1), h("span", { class: "who" }, h("b", null, t.team), h("small", null, t.seasons.join(", "))), value(t.n, t.n === 1 ? "title" : "titles"))))),
      h("div", { class: "actions" }, link(T(`stats/records/${d.scope}`), { class: "btn soft", "data-same": "1" }, "All-time records"))];
  }

  /* Everyone's totals over all seasons; a name opens into season by season. */
  function careers(all, d) {
    let by = RANK[0], text = "", n = 20;
    const list = h("div", { class: "seasons" }), seasonName = (s) => s.no ? "S" + s.no : s.name;
    const draw = () => {
      const [key, , kind, limited, way] = by, word = text.trim().toLowerCase();
      const pool = all.players.filter((p) => (word ? (p.name || "").toLowerCase().includes(word) : p[key]) && p[key] != null && (word || !limited || (kind === "bat" ? p.b : p.bb) >= 100)).sort((a, b) => way ? a[key] - b[key] : b[key] - a[key]);
      const person = (p, i) => {
        const box = h("details", { class: "season line" }, h("summary", null, h("span", { class: "rank" }, i + 1), h("span", { class: "who" }, h("b", null, p.name), h("small", null, `${plural(p.seasons.length, "season")}, ${plural(p.m, "match", "matches")}, ${p.team || ""}`)), value(show(p[key], key), "")));
        box.addEventListener("toggle", () => { if (box.open && !box.querySelector("table")) box.append(grid([["Season", (s) => s.t && s.key ? link(`/t/${s.t}/p/${s.key}`, { class: "more" }, seasonName(s)) : seasonName(s)], ["Team", (s) => s.team, "l"], ["M", (s) => show(s.m)], ["Runs", (s) => show(s.r)], ["HS", (s) => s.hs ? s.hs + (s.hsn ? "*" : "") : HQ.DASH], ["Avg", (s) => show(s.avg, "avg")], ["SR", (s) => show(s.sr, "sr")], ["6s", (s) => show(s.s6)], ["Wkts", (s) => show(s.w)], ["Best", (s) => s.bf || HQ.DASH], ["Econ", (s) => show(s.econ, "econ")]],
          [...p.seasons.slice().reverse(), Object.assign({}, p, { no: null, name: "All seasons", t: null })])); });
        return box;
      };
      list.replaceChildren(...(pool.length ? pool.slice(0, n).map(person) : [empty("Nobody found", word ? "Check the spelling, or try part of the name." : "Player figures appear after the first match.")]),
        ...(pool.length > n ? [h("button", { type: "button", class: "btn soft", onclick: () => { n += 30; draw(); } }, "Show more")] : []));
    };
    draw();
    return [h("div", { class: "filters many" }, select("Rank by", RANK.map((r) => [r[0], r[1]]), "r", (v) => { by = RANK.find((r) => r[0] === v); draw(); }),
      h("label", { class: "field" }, h("span", null, "Find a player"), h("input", { type: "search", placeholder: "Name", autocomplete: "off", oninput: (e) => { text = e.target.value; n = 20; draw(); } }))),
    note(`Totals over ${plural(d.seasons.filter((s) => s.players).length, "season")}. Tap a name to see each season. Rate lists need 100 balls.`), list];
  }

  function franchises(d) {
    if (!d.teams.length) return empty("No teams yet", "Teams appear once a season has squads or results.");
    return [h("div", { class: "seasons" }, d.teams.map((t, i) => h("details", { class: "season line" }, h("summary", null, h("span", { class: "rank" }, i + 1), h("span", { class: "who" }, h("b", null, t.name), h("small", null, [plural(t.n, "season"), t.finals && plural(t.finals, "final"), t.played && `won ${t.won} of ${t.played}`].filter(Boolean).join(", "))), value(t.titles, t.titles === 1 ? "title" : "titles")),
      h("dl", { class: "prizes" }, [["Win rate", t.rate != null && t.rate + "%"], ["Reached playoffs", t.playoffs > 0 && plural(t.playoffs, "time")], ["Longest winning run", t.streak > 0 && plural(t.streak, "match", "matches")], ["Most runs", t.runs && `${t.runs.name}, ${show(t.runs.v)}`], ["Most wickets", t.wickets && `${t.wickets.name}, ${show(t.wickets.v)}`]].filter((x) => x[1]).map(([k, v]) => h("div", null, h("dt", null, k), h("dd", null, v)))),
      grid([["Season", (s) => "S" + s.no], ["Place", (s) => s.pos ? HQ.ordinal(s.pos) : HQ.DASH], ["Won", (s) => show(s.won)], ["Lost", (s) => show(s.lost)], ["Finish", (s) => s.title ? "Champions" : s.final ? "Runners-up" : s.playoff ? "Playoffs" : HQ.DASH]], t.seasons)))),
    note("Win records count seasons whose match results are on record.")];
  }
  const captains = (d) => d.captains.length ? [h("div", { class: "list" }, d.captains.map((c, i) => h("div", { class: "row" }, h("span", { class: "rank" }, i + 1), h("span", { class: "who" }, h("b", null, c.name), h("small", null, `Won ${c.w} of ${c.m}, ${c.rate}%`)), value(c.w, c.w === 1 ? "win" : "wins")))), note("Players named captain in a finished match, over every season.")] : empty("No captains on record", "They count from matches whose scorecard names the captain.");

  /* ── Filters: the bot's /statstour choices, for everyone at once ── */
  const ASK = [["span", "Seasons", [["", "This season"], ["all", "All seasons"]]], ["result", "Result", [["", "Any result"], ["won", "Won"], ["lost", "Lost"]]], ["phase", "Part of innings", [["", "Whole innings"], ["pp", "Powerplay"], ["mid", "Middle overs"], ["dth", "Death overs"]]],
    ["style", "Bowling type", [["", "Pace and spin"], ["Pace", "Pace"], ["Spin", "Spin"]]], ["role", "Batting order", [["", "Either innings"], ["first", "Team batted first"], ["chase", "Team chased"]]], ["side", "Ground", [["", "Home and away"], ["home", "Home"], ["away", "Away"]]],
    ["stage", "Stage", [["", "All stages"], ["league", "League matches"], ["playoffs", "Playoffs"]]], ["last", "Recent form", [["", "Every match"], ["3", "Last 3"], ["5", "Last 5"], ["10", "Last 10"]]]];
  const RANK = [["r", "Runs", "bat"], ["avg", "Batting average", "bat"], ["sr", "Batting strike rate", "bat", 1], ["s6", "Sixes", "bat"], ["s4", "Fours", "bat"], ["hs", "Highest score", "bat"], ["w", "Wickets", "bowl"], ["econ", "Economy", "bowl", 1, -1], ["bavg", "Bowling average", "bowl", 0, -1], ["m", "Matches", ""]];
  async function filtered(ov, parts) {
    /* Choices live in the address, so a filtered list can be shared. */
    const on = {};
    parts.forEach((x) => { const [k, ...v] = x.split("."); if (v.length) on[k] = v.join("."); });
    const slug = (v) => encodeURIComponent(v), keep = (o) => Object.entries(o).filter(([, v]) => v).map(([k, v]) => k + "." + slug(v)).join("/");
    const value = (k) => on[k] ? decodeURIComponent(on[k]) : "";
    const ask = Object.keys(on).filter((k) => k !== "by").map((k) => k + "=" + slug(value(k))).join("&");
    const d = await get(api("explore" + (ask ? "?" + ask : "")));
    const set = (k) => (v) => { const next = Object.fromEntries(Object.keys(on).map((x) => [x, value(x)])); next[k] = v; const tail = keep(next); HQ.go(T("stats/filter" + (tail ? "/" + tail : "")), { same: true }); };
    const by = RANK.find((r) => r[0] === value("by")) || RANK[0], [key, title, kind, limited, way] = by;
    const enough = (p) => p[key] != null && (kind === "bat" ? p.b > 0 && (!limited || p.b >= d.min_bat) : kind === "bowl" ? p.bb > 0 && (!limited || p.bb >= d.min_bowl) : p.m > 0) && (p[key] !== 0 || way);
    const rows = d.players.filter(enough).sort((a, b) => (way ? a[key] - b[key] : b[key] - a[key]) || b.r - a.r || b.w - a.w);
    const said = ASK.filter(([k]) => value(k)).map(([k, , items]) => items.find((i) => i[0] === value(k))).filter(Boolean).map((i) => i[1]);
    if (value("pitch")) said.push(`${value("pitch")} pitch`); if (value("opp")) said.push(`v ${value("opp")}`);
    const box = ([k, t, items]) => select(t, items, value(k), set(k)), rest = ASK.slice(3), hidden = [...rest.map((x) => x[0]), "pitch", "opp"].filter(value).length;
    const fields = h("div", null, h("div", { class: "filters many" }, select("Rank by", RANK.map((r) => [r[0], r[1]]), key, set("by")), ASK.slice(0, 3).map(box)),
      h("details", { class: "as-table extra", open: hidden > 0 }, h("summary", null, hidden ? `More filters (${hidden} on)` : "More filters: bowling type, pitch, ground, form"), h("div", { class: "filters many" }, rest.map(box), d.pitches.length > 0 && select("Pitch", [["", "Any pitch"], ...d.pitches.map((p) => [p, p])], value("pitch"), set("pitch")), select("Against", [["", "Any team"], ...d.teams.map((t) => [t, t])], value("opp"), set("opp")))));
    let n = 15;
    const line = (p) => kind === "bowl" ? `${p.w} for ${p.rc} in ${plural(p.bb, "ball")}` : kind === "bat" ? `${plural(p.r, "run")} off ${p.b}` : `${p.r} runs, ${p.w} wkts`;
    const list = h("div", { class: "list" }), draw = () => list.replaceChildren(...rows.slice(0, n).map((p, i) => link(`/t/${p.t}/p/${p.link}`, { class: "row person" }, h("span", { class: "rank" }, i + 1), avatar(p), h("span", { class: "who" }, h("b", null, p.name), h("small", null, [line(p), plural(p.m, "match", "matches"), p.team].join(", "))), h("span", { class: "val" }, h("b", null, show(p[key], key))))),
      ...(rows.length > n ? [h("button", { type: "button", class: "row more", style: { width: "100%", "justify-content": "center" }, onclick: () => { n += 25; draw(); } }, "Show more")] : []));
    draw();
    const least = limited ? ` Minimum ${kind === "bat" ? d.min_bat + " balls faced" : d.min_bowl + " balls bowled"}.` : "";
    return [fields, h("div", { class: "block-head" }, h("h2", null, title), Object.keys(on).length > 0 && link(T("stats/filter"), { class: "more", "data-same": "1" }, "Clear filters")),
      note([said.length ? said.join(", ") : "No filters yet: choose from the boxes above", `. ${plural(d.matches, "match", "matches")}`, d.balls && d.matches < d.of ? ` with a ball-by-ball record, of ${d.of}` : "", d.seasons > 1 ? ` across ${d.seasons} seasons` : "", ".", least].join("")),
      rows.length ? list : empty("Nobody matches", "Take a filter off, or choose another list."),
      rows.length > 0 && asTable([["Player", (p) => link(`/t/${p.t}/p/${p.link}`, null, p.name)], ["M", (p) => p.m], ["Runs", (p) => p.r], ["Balls", (p) => p.b], ["Avg", (p) => show(p.avg, "avg")], ["SR", (p) => show(p.sr, "sr")], ["6s", (p) => p.s6], ["Wkts", (p) => p.w], ["Econ", (p) => show(p.econ, "econ")], ["Bowl avg", (p) => show(p.bavg, "bavg")]], rows.slice(0, 100))];
  }

  /* ── Records ───────────────────────────────────────────────────── */
  async function records(route) {
    const scope = route.args[1] || "", d = scope ? null : await get(api("players")), all = await get("/api/records" + (scope ? "?scope=" + scope : ""));
    const picks = h("div", { class: "filters" }, select("Records from", [["", "This tournament"], ...all.scopes.map((s) => [s.key, "All time: " + s.label])], scope, (v) => HQ.go(T("stats/records" + (v ? "/" + v : "")), { same: true })));
    if (!scope) {
      const boards = d.innings.filter((b) => b.rows.length);
      return [bar("records"), picks, boards.length ? h("div", { class: "boards" }, boards.map(inningsBoard)) : empty("No records yet", "They are set by the first finished match.")];
    }
    const boards = all.boards.filter((b) => b.rows.length);
    if (!boards.length) return [bar("records"), picks, empty("No records here yet", "They build up as tournaments of this kind are played.")];
    const box = h("div"), pick = (key) => { const b = boards.find((x) => x.key === key); const list = h("div", { class: "list" }); list.replaceChildren(...b.rows.slice(0, 25).map((p, i) => (p.key ? (...kids) => link(`/t/${p.t}/p/${p.key}`, { class: "row person" }, ...kids) : (...kids) => h("div", { class: "row person" }, ...kids))(h("span", { class: "rank" }, i + 1), avatar(p), h("span", { class: "who" }, h("b", null, p.name), h("small", null, [p.team, plural(p.m, "match", "matches")].filter(Boolean).join(", "))), h("span", { class: "val" }, h("b", null, show(p.v, b.key)), b.unit && h("small", null, b.unit))))); box.replaceChildren(list, b.needs ? note(`Minimum ${all.min_balls} balls ${b.needs === "bat" ? "faced" : "bowled"}.`) : ""); };
    pick(boards[0].key);
    const roll = all.champions.filter((c) => c.champion);
    const cap = (x) => x && (x.player || x.team) ? h("span", null, x.player || x.team, h("small", { class: "muted", style: { display: "block" } }, x.value || "")) : HQ.DASH;
    return [bar("records"), picks, h("div", { class: "filters" }, select("Record", boards.map((b) => [b.key, b.label]), boards[0].key, pick)), box,
      roll.length > 0 && section("Past winners", null, grid([["Tournament", (c) => link(`/t/${c.t}`, null, c.name)], ["Champions", (c) => cap(c.champion), "l"], ["Orange Cap", (c) => cap(c.orange_cap), "l"], ["Purple Cap", (c) => cap(c.purple_cap), "l"], ["MVP", (c) => cap(c.mvp), "l"]], roll))];
  }
  function inningsBoard(b) {
    let n = 5;
    const list = h("div", { class: "list" }), side = (r) => r.names ? r.names.join(" and ") : r.name || r.team;
    const draw = () => list.replaceChildren(...b.rows.slice(0, n).map((r, i) => link(T("m/" + r.match), { class: "row" }, h("span", { class: "rank" }, i + 1), h("span", { class: "who" }, h("b", null, side(r)), h("small", null, detail(b, r))), h("span", { class: "val" }, h("b", null, r.v), r.unit && h("small", null, r.unit)))),
      ...(b.rows.length > n ? [h("button", { type: "button", class: "row more", style: { width: "100%", "justify-content": "center" }, onclick: () => { n = 25; draw(); } }, "Show more")] : []));
    draw();
    return h("section", null, h("div", { class: "block-head" }, h("h2", null, b.label)), list);
  }
  function detail(b, r) {
    const parts = [];
    if (b.type === "bat" && b.key === "scores") parts.push(`${r.b} balls, ${r.s4} fours, ${r.s6} sixes`);
    else if (b.type === "bat") parts.push(`${r.r}${r.no ? "*" : ""} off ${r.b}`);
    else if (b.key === "miserly") parts.push(`${r.w}/${r.rc} in ${r.o} overs`);
    else if (b.type === "bowl") parts.push(`${r.o} overs`);
    else if (r.note) parts.push(r.note);
    if (r.opp) parts.push(`v ${r.opp}`);
    if (r.date) parts.push(when(r.date));
    return parts.join(", ");
  }

  /* ── Grounds and trends ────────────────────────────────────────── */
  function grounds(ov) {
    const t = ov.trends;
    if (!t || !t.m) return empty("No trends yet", "They appear after the first finished match.");
    const share = t.decided ? Math.round((t.bat_first / t.decided) * 100) : null, phase = { pp: "Powerplay", mid: "Middle overs", dth: "Death overs" }, parts = Object.entries(t.phases || {}).filter(([, p]) => p.b), top = Math.max(...parts.map(([, p]) => p.rr), 1);
    const where = (rows, name) => rows.length > 0 && grid([[name, (r) => r.name], ["Mat", (r) => r.m], ["1st inns", (r) => show(r.first), null, "Average first innings"], ["2nd inns", (r) => show(r.second), null, "Average second innings"], ["High", (r) => show(r.high)], ["Bat 1st won", (r) => r.decided ? `${r.bat_first} of ${r.decided}` : HQ.DASH], ["Wkts/match", (r) => (r.wickets / r.m).toFixed(1)]], rows);
    return [h("div", { class: "facts" }, [[t.first, "average first innings", ""], [t.rr == null ? HQ.DASH : t.rr.toFixed(2), "runs an over", ""], [show(t.sixes), "sixes", `${show(t.fours)} fours`], share != null && [share + "%", "won by the side batting first", `${t.bat_first} of ${t.decided} decided matches`]].filter(Boolean).map(([n, b, p]) => h("div", { class: "fact" }, h("span", { class: "n" }, n), h("b", null, b), p && h("p", null, p)))),
      h("div", { class: "cols even", style: { "margin-top": "26px" } },
        t.rounds.length > 1 && section("Runs an over by round", null, h("div", { class: "panel" }, C.line(t.rounds, "rr", { label: "Runs an over in each round", tell: (r) => `${r.rr.toFixed(2)} an over, ${plural(r.m, "match", "matches")}` }))),
        parts.length > 0 && section("Parts of the innings", null, h("div", { class: "panel" }, h("div", { class: "bars" }, parts.map(([k, p]) => h("div", { class: "bar" }, h("span", null, phase[k], " ", h("small", null, `a wicket every ${p.w ? (p.b / p.w).toFixed(0) : HQ.DASH} balls`)), h("b", null, p.rr.toFixed(2)), h("div", { class: "track" }, h("i", { style: { width: (p.rr / top) * 100 + "%" } })))))), note(`Runs an over, from ${t.recorded} of ${t.m} matches with a ball-by-ball record.`))),
      section("Grounds", null, where(t.venues, "Ground") || note("Grounds weren't recorded.")), t.pitches.length > 0 && section("Pitches", null, where(t.pitches, "Pitch"))];
  }
  HQ.rivalPicker = rivalPicker;
})();
