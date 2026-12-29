/* Stats HQ: a league's archive: every match, the explorer, records, grounds, head to head and downloads. */
(function () {
  "use strict";
  const { h, icon, show, plural, when, link, avatar, section, empty, note, choice, select, grid, get } = HQ;
  const enc = encodeURIComponent, archive = HQ.archive = {};
  const who = (name, small) => h("span", { class: "who" }, h("b", null, name), small && h("small", null, small));
  const val = (v, unit) => h("span", { class: "val" }, h("b", null, v), unit && h("small", null, unit));
  const span = (ctx) => ctx.one ? (ctx.one.no ? "Season " + ctx.one.no : ctx.one.name) : "All seasons";
  const head = (ctx, title) => h("div", { class: "block-head" }, h("h1", null, title), h("small", { class: "muted" }, span(ctx)));
  const saved = (n) => n > 0 && note(`${plural(n, "older season")} kept only totals. ${n === 1 ? "It counts" : "They count"} here, but not once you filter by opponent, ground, pitch or stage.`);
  const at = (ctx, p, given, ...kids) => p.id ? link(ctx.L("player/" + enc(p.id)), given, ...kids) : h("div", given, ...kids);
  const query = (given) => Object.entries(given).filter(([, v]) => v).map(([k, v]) => k + "=" + enc(v)).join("&");
  /* Choices are kept in the address as name.value, so a list can be shared and Back undoes one. */
  const chosen = (args) => Object.fromEntries(args.map((x) => { const i = x.indexOf("."); return [x.slice(0, i), x.slice(i + 1)]; }).filter(([k]) => k));
  function setter(ctx, view, on) {
    return (key) => (value) => { const next = Object.assign({}, on, { [key]: value }); if (key !== "page") delete next.page; const tail = Object.entries(next).filter(([, v]) => v).map(([k, v]) => enc(k + "." + v)).join("/"); HQ.go(ctx.L(view + (tail ? "/" + tail : "")), { same: key !== "page" }); };
  }
  function pager(d, go) {
    const last = Math.max(1, Math.ceil(d.total / d.size));
    const step = (to, text) => h("button", { type: "button", class: "btn soft", "aria-disabled": to < 1 || to > last ? "true" : null, disabled: to < 1 || to > last, onclick: () => go(to > 1 ? String(to) : "") }, text);
    return last > 1 && h("div", { class: "pager" }, step(d.page - 1, "Back"), h("small", { class: "muted" }, `Page ${d.page} of ${last}`), step(d.page + 1, "Next"));
  }
  const typed = (label, value, pick, hint) => h("label", { class: "field" }, h("span", null, label), h("input", { type: "search", value, placeholder: hint, autocomplete: "off", enterkeyhint: "search", onchange: (e) => pick(e.target.value.trim()) }));

  /* ── The way in, from a league's front page ────────────────────── */
  archive.doors = (ctx) => ctx.league.series && h("nav", { class: "doors", "aria-label": "Look closer" }, [["matches", "Matches", "Every result and fixture"], ["explore", "Stats explorer", "By team, ground, pitch"], ["records", "Record book", "Every list, fully ranked"],
    ["versus", "Head to head", "Teams or players"], ["grounds", "Grounds", "Scoring and pitches"], ["download", "Download", "Excel or CSV"]].map(([to, name, text]) => link(ctx.L(to), null, h("b", null, name), h("small", null, text))));

  /* ── Matches ───────────────────────────────────────────────────── */
  function game(m, withSeason) {
    const line = (team, score) => h("span", { class: "m-side" + (m.winner && m.winner === team ? " won" : "") }, h("span", { class: "m-name" }, team), h("b", null, score || ""));
    const kids = [h("span", { class: "m-meta" }, h("span", null, [withSeason && "S" + m.ref, m.stage !== "league" ? m.stage_label : m.no ? "Match " + m.no : null].filter(Boolean).join(", ")), m.status === "live" && h("em", { class: "live" }, "Live"), h("span", { class: "m-where" }, m.venue)),
      line(m.t1, m.s1), line(m.t2, m.s2), h("span", { class: "m-result" }, m.status === "completed" ? [m.result || "Completed", m.simulated && "simulated"].filter(Boolean).join(", ") : m.pitch ? m.pitch + " pitch" : "Not played yet")];
    return m.t && m.id ? link(`/t/${m.t}/m/${m.id}`, { class: "match old" }, ...kids) : h("div", { class: "match old" }, ...kids);
  }
  archive.matches = async (ctx, api, args) => {
    const d = await get(api + "/matches"), on = chosen(args), set = setter(ctx, "matches", on), all = !ctx.one;
    const mine = (rows) => rows.filter((m) => !on.team || m.t1 === on.team || m.t2 === on.team), next = [...mine(d.live), ...mine(d.upcoming)], done = mine(d.results), kind = on.show || (done.length ? "" : "next");
    const rows = kind === "next" ? next : done, list = h("div", { class: "list" });
    let n = 20;
    const draw = () => list.replaceChildren(...rows.slice(0, n).map((m) => game(m, all)), ...(rows.length > n ? [h("button", { type: "button", class: "row more", style: { width: "100%", "justify-content": "center" }, onclick: () => { n += 40; draw(); } }, "Show more")] : []));
    draw();
    return [head(ctx, "Matches"), h("div", { class: "filters" }, select("Team", [["", "Every team"], ...d.teams.map((t) => [t, t])], on.team || "", set("team"))),
      h("div", { style: { "margin-bottom": "14px" } }, choice([["", `Results (${done.length})`], ["next", `To play (${next.length})`]], kind, set("show"), "Which matches")),
      rows.length ? list : empty(kind === "next" ? "Nothing left to play" : "No results yet", kind === "next" ? "Every match on the schedule has a result." : "They appear after the first match.")];
  };

  /* ── The explorer ──────────────────────────────────────────────── */
  archive.explore = async (ctx, api, args) => {
    const on = chosen(args), d = await get(api + "/explore?" + query(on)), set = setter(ctx, "explore", on), bowl = on.by === "bowl";
    const pick = (label, key, items, any) => items.length > 0 && select(label, [["", any], ...items.map((x) => Array.isArray(x) ? x : [x, x])], on[key] || "", set(key));
    const said = [on.team, on.opponent && "v " + on.opponent, on.venue && "at " + on.venue, on.pitch && on.pitch + " pitch", on.stage && (d.stages.find((x) => x[0] === on.stage) || [])[1], on.player && `“${on.player}”`].filter(Boolean);
    const line = (p) => bowl ? [p.w != null && `${plural(p.w, "wicket")} for ${show(p.rc)}`, p.team] : [p.b != null && `off ${plural(p.b, "ball")}`, p.team];
    const from = (d.page - 1) * d.size;
    return [head(ctx, "Stats explorer"), h("div", { style: { "margin-bottom": "12px" } }, choice([["", "Batting"], ["bowl", "Bowling"]], on.by || "", set("by"), "Kind of stat")),
      h("div", { class: "filters many" }, pick("Team", "team", d.teams, "Any team"), pick("Against", "opponent", d.opponents, "Any team"), pick("Ground", "venue", d.venues, "Any ground"), pick("Pitch", "pitch", d.pitches, "Any pitch"), pick("Stage", "stage", d.stages, "Any stage"), typed("Player", on.player || "", set("player"), "Name")),
      h("div", { class: "block-head" }, h("h2", null, bowl ? "Most wickets" : "Most runs"), said.length > 0 && link(ctx.L("explore" + (bowl ? "/by.bowl" : "")), { class: "more", "data-same": "1" }, "Clear filters")),
      note(`${said.length ? said.join(", ") + ". " : ""}${plural(d.matches, "match", "matches")}, ${plural(d.total, "player")}.`), !said.length && saved(d.saved),
      d.rows.length ? h("div", { class: "list" }, d.rows.map((p, i) => at(ctx, p, { class: "row person" }, h("span", { class: "rank" }, from + i + 1), avatar(p), who(p.name, line(p).filter(Boolean).join(", ")), val(show(bowl ? p.w : p.r), bowl ? "wkts" : "runs")))) : empty("Nobody matches", "Take a filter off."),
      pager(d, set("page")),
      d.rows.length > 0 && HQ.asTable([["Player", (p) => p.name], ["M", (p) => show(p.m)], ...(bowl ? [["Balls", (p) => show(p.bb)], ["Runs", (p) => show(p.rc)], ["Wkts", (p) => show(p.w)], ["Best", (p) => p.bf || HQ.DASH], ["Econ", (p) => show(p.econ, "econ")], ["Avg", (p) => show(p.bavg, "bavg")], ["SR", (p) => show(p.bsr, "bsr")]]
        : [["Inns", (p) => show(p.inn)], ["Runs", (p) => show(p.r)], ["HS", (p) => show(p.hs)], ["Avg", (p) => show(p.avg, "avg")], ["SR", (p) => show(p.sr, "sr")], ["4s", (p) => show(p.s4)], ["6s", (p) => show(p.s6)], ["50", (p) => show(p.f50)], ["100", (p) => show(p.f100)], ["Dot %", (p) => show(p.bdp, "bdp")]])], d.rows)];
  };

  /* ── The record book ───────────────────────────────────────────── */
  archive.records = async (ctx, api, args) => {
    const on = chosen(args), d = await get(api + "/records?" + query(on)), set = setter(ctx, "records", on);
    if (!d.boards.length) return [head(ctx, "Record book"), empty("No records yet", "They appear after the first match.")];
    const row = (r) => {
      const kids = [h("span", { class: "rank" }, r.rank), d.kind === "player" && avatar(r), who(r.name, [r.note, r.team !== r.name && r.team, r.ref && !ctx.one && "S" + r.ref, !r.note && r.venue].filter(Boolean).join(", ")), val(r.v)];
      return r.t && r.m ? link(`/t/${r.t}/m/${r.m}`, { class: "row person" }, ...kids) : at(ctx, r, { class: "row person" }, ...kids);
    };
    return [head(ctx, "Record book"), h("div", { class: "filters" }, select("List", d.boards.map(([group, items]) => ({ group, items })), d.key, set("key")), typed("Find", on.q || "", set("q"), "Player, team or ground")),
      h("div", { class: "block-head" }, h("h2", null, d.label), h("small", { class: "muted" }, d.unit)), d.need && note(d.need),
      d.rows.length ? h("div", { class: "list" }, d.rows.map(row)) : empty("Nothing found", "Check the spelling, or try part of the name."), pager(d, set("page")),
      note(d.rows.some((r) => r.m) ? "Tap a record to open its match. Equal records share a place." : "Equal records share a place.")];
  };

  /* The best of the main lists, on a league's front page. It is added up after the page is shown. */
  archive.firsts = (ctx, api) => {
    if (!ctx.league.series) return null;
    const box = h("div", { class: "firsts" });
    get(api + "/records?key=first").then((d) => {
      if (!d.first.length) return;
      const card = (r) => link(ctx.L("records/" + enc("key." + r.key)), { class: "tile" }, h("small", null, r.label), h("b", null, r.v), h("small", null, [r.name, r.level > 1 && `and ${r.level - 1} more`].filter(Boolean).join(" ")));
      box.replaceChildren(section(ctx.one ? "Season records" : "All-time records", HQ.more(ctx.L("records"), "Record book"), h("div", { class: "tiles records" }, d.first.map(card))));
    }, () => {});
    return box;
  };

  /* ── Grounds ───────────────────────────────────────────────────── */
  const chased = (r) => r.decided ? `${r.chased} of ${r.decided}` : HQ.DASH;
  archive.grounds = async (ctx, api) => {
    const d = await get(api + "/grounds"), cols = (name, cell) => [[name, cell], ["Mat", (r) => r.m], ["1st inns", (r) => show(r.first), null, "Average first innings"], ["2nd inns", (r) => show(r.second), null, "Average second innings"], ["High", (r) => show(r.high)], ["Chases won", chased], ["Wkts/match", (r) => r.wickets == null ? HQ.DASH : r.wickets.toFixed(1)]];
    return [head(ctx, "Grounds and pitches"), d.venues.length ? [h("div", { style: { "margin-top": "14px" } }, grid(cols("Ground", (r) => link(ctx.L("ground/" + enc(r.name)), { class: "more" }, r.name)), d.venues)), note("Tap a ground to see who does well there.")] : empty("No grounds on record", "They count from finished matches with a scorecard."),
      d.pitches.length > 0 && section("Pitches", null, grid(cols("Pitch", (r) => r.name), d.pitches))];
  };
  const PHASE = { powerplay: "Powerplay", middle: "Middle overs", death: "Death overs" };
  function phases(rows, both) {
    const bat = rows.filter((p) => p.side === "bat" && p.b), bowl = rows.filter((p) => p.side === "bowl" && p.b);
    return (bat.length > 0 || bowl.length > 0) && section("Parts of the innings", null, h("div", { class: "cols even" }, bat.length > 0 && grid([[both ? "Batting" : "Phase", (p) => PHASE[p.phase] || p.phase], ["Runs", (p) => show(p.r)], ["Balls", (p) => show(p.b)], ["SR", (p) => show(p.sr, "sr")]], bat),
      bowl.length > 0 && grid([[both ? "Bowling" : "Bowlers", (p) => PHASE[p.phase] || p.phase], ["Wkts", (p) => show(p.w)], ["Runs", (p) => show(p.r)], ["Econ", (p) => show(p.econ, "econ")]], bowl)), note("From matches with a ball-by-ball record."));
  }
  archive.ground = async (ctx, api, args) => {
    const d = await get(api + "/grounds?name=" + enc(args[0] || "")), fact = (n, text, small) => h("div", { class: "fact" }, h("span", { class: "n" }, n), h("b", null, text), small && h("p", null, small));
    const top = (title, rows, key, unit, small) => rows.length > 0 && h("section", null, h("div", { class: "block-head" }, h("h2", null, title)), h("div", { class: "list" }, rows.map((p, i) => at(ctx, p, { class: "row person" }, h("span", { class: "rank" }, i + 1), avatar(p), who(p.name, small(p)), val(show(p[key]), unit)))));
    return [h("div", { class: "board league-head" }, h("p", null, `${ctx.d.label}, ${span(ctx).toLowerCase()}`), h("h1", null, d.name), h("p", null, plural(d.m, "match", "matches"))),
      h("div", { class: "facts", style: { "margin-top": "14px" } }, fact(d.first == null ? HQ.DASH : Math.round(d.first), "average first innings"), fact(show(d.second), "average second innings"), fact(show(d.high), "highest total"), fact(d.chases, "won by chasing", `of ${plural(d.m, "match", "matches")}`)),
      h("div", { class: "cols even", style: { "margin-top": "26px" } }, top("Most runs here", d.bat, "r", "runs", (p) => [p.team, plural(p.m, "match", "matches")].filter(Boolean).join(", ")), top("Most wickets here", d.bowl, "w", "wkts", (p) => [p.team, p.bf && "best " + p.bf].filter(Boolean).join(", "))),
      section("Teams here", null, grid([["Team", (t) => t.name], ["Mat", (t) => t.matches], ["Won", (t) => t.wins], ["Runs a match", (t) => t.runs == null ? HQ.DASH : Math.round(t.runs / t.matches)]], d.teams)),
      d.pitches.length > 0 && section("Pitches here", null, grid([["Pitch", (p) => p.name], ["Mat", (p) => p.matches], ["Runs a match", (p) => p.runs == null ? HQ.DASH : Math.round(p.runs / p.matches)]], d.pitches)),
      phases(d.phases), h("div", { class: "actions" }, link(ctx.L("explore/" + enc("venue." + d.name)), { class: "btn soft" }, "Every player here"), link(ctx.L("grounds"), { class: "btn soft" }, "All grounds"))];
  };

  /* ── Head to head ──────────────────────────────────────────────── */
  const duel = (label, a, b, text, less) => { const x = Number(a) || 0, y = Number(b) || 0, most = Math.max(x, y, 0) || 1, win = a == null || b == null || x === y ? 0 : (x > y) !== !!less ? 1 : 2, t = text || show;
    return h("div", { class: "vs" }, h("b", { class: win === 1 ? "up" : null }, a == null ? HQ.DASH : t(a)), h("div", null, h("small", null, label), h("div", { class: "duo" }, h("span", null, h("i", { style: { width: (Math.max(x, 0) / most) * 100 + "%" } })), h("span", null, h("i", { style: { width: (Math.max(y, 0) / most) * 100 + "%" } })))), h("b", { class: win === 2 ? "up" : null }, b == null ? HQ.DASH : t(b))); };
  const names = (a, b) => h("div", { class: "block-head" }, h("h2", null, a), h("h2", { style: { "text-align": "right" } }, b));
  archive.versus = async (ctx, api, args) => {
    const on = chosen(args), players = on.kind === "players", set = setter(ctx, "versus", on), all = await get(api + "/versus" + (players ? "?kind=players" : "")), list = all.names.slice().sort((a, b) => a.localeCompare(b));
    const known = (x) => list.includes(x) ? x : "", a = known(on.a) || all.names[0] || "", b = known(on.b) || all.names.find((x) => x !== a) || "";
    const pick = (label, key, now, other) => select(label, list.filter((x) => x !== other).map((x) => [x, x]), now, (v) => HQ.go(ctx.L("versus/" + [players && "kind.players", "a." + (key === "a" ? v : a), "b." + (key === "b" ? v : b)].filter(Boolean).map(enc).join("/")), { same: true }));
    const start = [head(ctx, "Head to head"), h("div", { style: { "margin-bottom": "12px" } }, choice([["", "Teams"], ["players", "Players"]], on.kind || "", (v) => HQ.go(ctx.L("versus" + (v ? "/kind.players" : "")), { same: true }), "Teams or players"))];
    if (!a || !b) return [...start, empty("Not enough to compare", "Two are needed. They appear once matches are played.")];
    const d = await get(api + "/versus?" + query({ kind: players ? "players" : "", a, b }));
    start.push(h("div", { class: "filters" }, pick("First", "a", a, b), pick("Second", "b", b, a)));
    if (d.message) return [...start, empty("Can't compare these", d.message)];
    return [...start, ...(players ? people(ctx, d) : sides(ctx, d))];
  };
  function sides(ctx, d) {
    if (!d.met) return [empty("They haven't met", `${d.a.name} and ${d.b.name} have no finished match on record ${ctx.one ? "in this season" : "in this league"}.`)];
    const more = [d.tied && plural(d.tied, "tie"), d.nr && `${d.nr} without a result`].filter(Boolean).join(", ");
    return [names(d.a.name, d.b.name), h("div", { class: "panel versus" }, duel("Won", d.a.won, d.b.won), duel("Highest total", d.a.high, d.b.high), duel("Average total", d.a.avg && Math.round(d.a.avg), d.b.avg && Math.round(d.b.avg))),
      note(`${plural(d.met, "meeting")}${more ? ", " + more : ""}. Totals are from these matches only.`),
      d.seasons.length > 1 && section("Season by season", null, grid([["Season", (s) => "S" + s.ref], ["Met", (s) => s.m], [d.a.name, (s) => s.a], [d.b.name, (s) => s.b]], d.seasons)),
      section("Meetings", null, h("div", { class: "list" }, d.games.map((m) => game(m, !ctx.one))))];
  }
  /* Best figures as one number, so that 4/20 beats 4/31, and back again. */
  const figure = (p) => { const m = /^(\d+)\/(\d+)$/.exec(p.bf || ""); return m ? m[1] * 1000 - m[2] : null; };
  const figureText = (n) => { const w = Math.max(0, Math.ceil(n / 1000)); return `${w}/${w * 1000 - n}`; };
  /* Two bowlers are compared on bowling, two batters on batting, everybody else on both. */
  function people(ctx, d) {
    const a = d.a, b = d.b, both = d.on === "both", rate = (key) => (v) => show(v, key);
    /* A figure neither of them has yet says nothing. */
    const any = (key, label, x, y, ...more) => !!(x[key] || y[key]) && duel(label, x[key], y[key], ...more);
    const batting = (x, y) => [duel("Runs", x.r, y.r), any("avg", "Batting average", x, y, rate("avg")), duel("Strike rate", x.sr, y.sr, rate("sr")), duel("Highest score", x.hs, y.hs), any("f50", "Fifties", x, y), any("f100", "Hundreds", x, y), any("s4", "Fours", x, y), any("s6", "Sixes", x, y)];
    const bowling = (x, y) => [duel("Wickets", x.w, y.w), duel("Best bowling", figure(x), figure(y), figureText), duel("Economy", x.econ, y.econ, rate("econ"), true), any("bavg", "Bowling average", x, y, rate("bavg"), true), any("bsr", "Balls for each wicket", x, y, rate("bsr"), true),
      x.wdp != null && y.wdp != null && duel("Dot balls %", x.wdp, y.wdp, rate("wdp")), any("w3", "3 wickets or more", x, y), any("w5", "5 wickets or more", x, y)];
    const part = (title, rows) => h("div", { class: "panel versus" }, both && h("h3", null, title), rows);
    const bars = (x, y) => [d.on !== "bowl" && part("Batting", batting(x, y)), d.on !== "bat" && part("Bowling", bowling(x, y))];
    return [h("div", { class: "block-head" }, at(ctx, a, { class: "more" }, a.name), at(ctx, b, { class: "more" }, b.name)), h("div", { class: "sides" }, h("div", { class: "panel versus" }, duel("Matches", a.m, b.m), any("potm", "Player of the Match", a, b)), bars(a, b)),
      both && d.duels.length > 0 && section("When they faced each other", null, grid([["Batter", (x) => x.bat], ["Bowler", (x) => x.bowl], ["Runs", (x) => x.r], ["Balls", (x) => x.b], ["Out", (x) => x.out], ["Dots", (x) => x.dots], ["4s", (x) => x.s4], ["6s", (x) => x.s6], ["SR", (x) => show(x.sr, "sr")]], d.duels), note("From matches with a ball-by-ball record.")),
      d.met > 0 ? section(`In the ${plural(d.met, "match", "matches")} both played`, null, h("div", { class: "sides" }, bars(a.met, b.met))) : note("They haven't played in the same match.")];
  }

  /* ── A player's career page, closer ────────────────────────────── */
  archive.closer = async (ctx, api, p) => {
    let d;
    try { d = await get(api + "/person?name=" + enc(p.name)); } catch (e) { return null; }
    const did = (r) => [r.bat && `${r.r == null ? "?" : r.r}${r.b != null ? ` (${r.b})` : ""}`, r.bowl && `${r.w == null ? "?" : r.w}/${r.rc == null ? "?" : r.rc}`].filter(Boolean).join(" and ") || "Did not bat or bowl";
    const row = (r) => { const kids = [who(did(r), [r.v && "v " + r.v, r.ref && "S" + r.ref, r.venue].filter(Boolean).join(", ")), h("small", { class: "muted" }, when(r.date))]; return r.t && r.id ? link(`/t/${r.t}/m/${r.id}`, { class: "row" }, ...kids) : h("div", { class: "row" }, ...kids); };
    const box = h("div"), KINDS = [["opponent", "Opponent"], ["venue", "Ground"], ["pitch", "Pitch"]].filter(([k]) => d.splits[k].length);
    const draw = (k) => box.replaceChildren(grid([[KINDS.find((x) => x[0] === k)[1], (s) => s.name], ["M", (s) => show(s.m)], ["Runs", (s) => show(s.r)], ["Avg", (s) => show(s.avg, "avg")], ["SR", (s) => show(s.sr, "sr")], ["Wkts", (s) => show(s.w)], ["Econ", (s) => show(s.econ, "econ")]], d.splits[k]));
    if (KINDS.length) draw(KINDS[0][0]);
    return [d.recent.length > 0 && section("Last matches", null, h("div", { class: "list" }, d.recent.slice(0, 5).map(row)), d.form.m > 0 && note(`Last ${plural(d.form.m, "match", "matches")}: ${[d.form.r != null && plural(d.form.r, "run"), d.form.w != null && plural(d.form.w, "wicket")].filter(Boolean).join(", ")}.`)),
      KINDS.length > 0 && section("Broken down", null, h("div", { style: { "margin-bottom": "12px" } }, choice(KINDS, KINDS[0][0], draw, "Break down by")), box), phases(d.phases, true),
      d.card && section("Card now", null, h("p", { class: "note" }, [`${d.card.ovr} overall`, d.card.bat && `batting ${d.card.bat}`, d.card.bowl && `bowling ${d.card.bowl}`, d.card.role, d.card.country].filter(Boolean).join(", "))),
      h("div", { class: "actions" }, link(ctx.L("versus/kind.players/" + enc("a." + p.name)), { class: "btn soft" }, "Compare with someone"))];
  };

  archive.latest = (ctx, d) => d.trades.length > 0 && section("Latest trades", d.trades.length > 2 && HQ.more(ctx.L("trades"), "All trades"), h("div", { class: "list" }, d.trades.slice(0, 2).map((t) => h("div", { class: "row" }, who(t.title, t.body), h("small", { class: "muted" }, when(t.date))))));

  /* ── Trades ────────────────────────────────────────────────────── */
  archive.trades = async (ctx, api) => {
    const d = await get(api + "/trades");
    return [head(ctx, "Trades"), d.trades.length ? h("div", { class: "list" }, d.trades.map((t) => h("div", { class: "row" }, who(t.title, t.body), h("small", { class: "muted" }, when(t.date))))) : empty("No trades yet", "Finished trades between teams are listed here.")];
  };

  /* ── Downloads ─────────────────────────────────────────────────── */
  /* Telegram's own window can't save a file, so there it is asked to. */
  HQ.save = (path) => {
    const app = window.Telegram && window.Telegram.WebApp, url = location.origin + path;
    if (HQ.initData && app && app.isVersionAtLeast && app.isVersionAtLeast("8.0") && app.downloadFile) return app.downloadFile({ url, file_name: "stats-" + path.split("?")[0].split("/").slice(-2).join("-") });
    if (HQ.initData && app && app.openLink) return app.openLink(url);
    const a = h("a", { href: path, download: "" }); document.body.append(a); a.click(); a.remove();
  };
  archive.download = async (ctx, api) => {
    const file = `/download/${ctx.league.key}/${ctx.one ? ctx.one.ref : "all"}`, go = (tail, name, text) => h("button", { type: "button", class: "row", style: { width: "100%", "text-align": "left" }, onclick: () => HQ.save(file + tail) }, who(name, text), icon("right"));
    return [head(ctx, "Download the figures"), h("div", { class: "list", style: { "margin-top": "14px" } }, go(".xlsx", "Excel workbook", "Totals, each season, and what every column means"), go(".csv", "CSV, one row a player", "Totals over the seasons chosen above"), !ctx.one && go(".csv?layout=seasons", "CSV, one row a player each season", "To compare seasons yourself")),
      note("Every player who has played, with batting, bowling, fielding and awards. A blank means it isn't known, not zero. Pick one season above to download only that one.")];
  };
})();
