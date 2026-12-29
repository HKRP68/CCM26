/* Stats HQ: a league over all its seasons, any one season of it, and the opening list of leagues. */
(function () {
  "use strict";
  const { h, icon, show, plural, when, link, avatar, section, more, empty, note, choice, select, grid, get, pages, best } = HQ;
  const BAT = 100, BOWL = 100; // Balls an all-time rate needs; one season uses its tournament's own limit.
  const STATS = [
    ["Batting", [["r", "Most runs", "runs"], ["hs", "Highest score", ""], ["avg", "Batting average", "", 1, "bat"], ["sr", "Batting strike rate", "", 1, "bat"], ["s6", "Most sixes", "sixes"], ["s4", "Most fours", "fours"], ["f50", "Most fifties", "50s"], ["f100", "Most hundreds", "100s"], ["dk", "Most ducks", "ducks"]]],
    ["Bowling", [["w", "Most wickets", "wkts"], ["bf", "Best figures", ""], ["econ", "Best economy", "", -1, "bowl"], ["bavg", "Bowling average", "", -1, "bowl"], ["bsr", "Bowling strike rate", "", -1, "bowl"], ["w3", "Three-wicket hauls", "3w"], ["w5", "Five-wicket hauls", "5w"], ["ht", "Hat-tricks", ""]]],
    ["Awards and matches", [["potm", "Player of the Match awards", "awards"], ["m", "Most matches", "matches"]]]];
  const METRIC = Object.fromEntries(STATS.flatMap(([group, rows]) => rows.map(([key, label, unit, way, needs]) => [key, { key, label, unit, way: way || 1, needs, group }])));
  const label = (x) => x.no ? "Season " + x.no : x.name;
  const row = (href, ...kids) => href ? link(href, { class: "row" }, ...kids) : h("div", { class: "row" }, ...kids);
  const value = (v, unit) => h("span", { class: "val" }, h("b", null, v), unit && h("small", null, unit));
  const who = (name, small) => h("span", { class: "who" }, h("b", null, name), small && h("small", null, small));
  const rank = (n) => h("span", { class: "rank" }, n);

  /* ── Which league a tournament is a season of ──────────────────── */
  const find = (tid) => { for (const l of (HQ.home || { leagues: [] }).leagues) if (l.series) { const x = l.seasons.find((s) => s.t === tid); if (x) return [l, x]; } return [null, null]; };
  HQ.leagueOf = (tid) => { const [l] = find(tid), any = (HQ.home || { leagues: [] }).leagues; return l ? l.key : any.length ? any[0].key : null; };
  function strip(league, on, path) {
    const chip = (ref, text, live) => link(path(ref), { class: "chip" + (ref === on ? " on" : "") + (live ? " on-now" : ""), "aria-current": ref === on ? "page" : null, "data-same": "1" }, text);
    const bar = h("nav", { class: "strip", "aria-label": `Seasons of ${league.label}` }, chip("all", "All seasons"), league.seasons.map((x) => chip(x.ref, label(x), x.live)));
    requestAnimationFrame(() => { const at = bar.querySelector(".on"); if (at) bar.scrollLeft = at.offsetLeft - bar.clientWidth / 2 + at.offsetWidth / 2; });
    return bar;
  }
  /* On a tournament's home page: the way back to the whole league, and across to other seasons. */
  HQ.seasonStrip = (tid) => { const [l, x] = find(tid); return l && strip(l, x.ref, (ref) => ref === x.ref ? "/t/" + tid : `/l/${l.key}${ref === "all" ? "" : "/" + ref}`); };

  /* ── The opening screen ────────────────────────────────────────── */
  pages.hub = async () => {
    const home = HQ.home, leagues = home.leagues.filter((l) => l.series), taken = new Set(leagues.flatMap((l) => l.seasons.map((x) => x.t))), rest = home.tournaments.filter((t) => !taken.has(t.id));
    const names = Object.fromEntries(home.tournaments.map((t) => [t.id, t.name])), live = ((home.live || {}).matches || []).filter((m) => m.fixture && names[m.tournament_id]);
    const card = (l) => {
      const won = l.seasons.find((x) => x.champion), now = l.seasons.find((x) => x.live);
      return h("div", { class: "league-card" }, link("/l/" + l.key, { class: "league-open" }, h("span", { class: "who" }, h("b", null, l.label), h("small", null, [plural(l.seasons.length, "season"), now && `${label(now)} is on now`].filter(Boolean).join(", "))), icon("right"),
        won && h("span", { class: "league-won" }, h("small", null, `${label(won)} champions`), h("b", null, won.champion))),
        h("div", { class: "strip in" }, l.seasons.map((x) => link(`/l/${l.key}/${x.ref}`, { class: "chip" + (x.live ? " on-now" : "") }, label(x)))));
    };
    return [h("h1", { class: "sr" }, "Leagues"), h("span", { class: "mark" }, h("img", { src: "/assets/mark.webp", alt: "CMU Season 7, the new era", width: 440, height: 189 })),
      live.length > 0 && section("Live now", null, h("div", { class: "list" }, live.map((m) => link(`/t/${m.tournament_id}/m/${m.fixture}`, { class: "row" }, who(`${m.batting_team} ${m.runs}/${m.wickets}`, `v ${m.bowling_team}, ${names[m.tournament_id]}`), h("em", { class: "live" }, "Live"))))),
      section("Leagues", null, h("div", { class: "league-cards" }, leagues.map(card))),
      rest.length > 0 && section("Other tournaments", null, h("div", { class: "list" }, rest.map((t) => link("/t/" + t.id, { class: "row" }, who(t.name, t.champion ? `Won by ${t.champion.name}` : [t.kind_label, t.total ? `${t.played} of ${t.total} played` : null].filter(Boolean).join(", ")), t.live && h("em", { class: "live" }, "On now"), icon("right"))))),
      home.news.length > 0 && section("News", null, h("div", { class: "list" }, home.news.slice(0, 3).map((n) => link("/news/" + n.id, { class: "row" }, who(n.title, when(n.date)), icon("right")))))];
  };

  /* ── A league ──────────────────────────────────────────────────── */
  pages.league = async (route) => {
    const league = HQ.home.leagues.find((l) => l.key === route.scope), view = route.args[0] || "";
    if (!league) { const gone = new Error("gone"); gone.status = 404; throw gone; }
    const base = "/api/seasons/" + route.scope;
    const [d, all, trades] = await Promise.all([get("/api/seasons?scope=" + route.scope), get(base + "/players"), !view && league.series && /^(all|\d+)$/.test(route.season) ? get(`${base}/${route.season}/trades`).catch(() => null) : null]);
    const at = route.season, one = at === "all" ? null : d.seasons.find((x) => x.ref === at);
    /* Never all-time figures under one season's address: either it is new and still being worked out, or it isn't there. */
    if (at !== "all" && !one) { const known = league.seasons.some((x) => x.ref === at), gone = new Error(known ? "This season was only just added. Try again in a minute." : "gone"); gone.status = known ? 503 : 404; throw gone; }
    /* The same league from every page: L("stats/r") keeps the season that is picked. */
    const L = (rest, season) => `/l/${route.scope}/${season || at}${rest ? "/" + rest : ""}`;
    const ctx = { league: { key: route.scope, label: d.label, series: d.series, seasons: d.seasons }, d, one, L, trades: trades || { trades: [] }, people: one ? season(all.players, one.ref) : all.players, bat: one ? one.min_bat : BAT, bowl: one ? one.min_bowl : BOWL };
    const top = strip(ctx.league, at, (r) => L(route.args.filter((x) => !x.startsWith("page.")).map(encodeURIComponent).join("/"), r));
    if (view === "stats") return [top, stats(ctx, route.args[1])];
    if (view === "players") return [top, players(ctx)];
    if (view === "player") return player(ctx, all.players, route.args[1], base + "/" + at);
    if (view === "teams" && d.series) return [top, teams(ctx, await get(base + "/history"))];
    if (view === "captains" && d.series) return captains(ctx, await get(base + "/history"));
    if (HQ.archive[view]) return [view !== "ground" && top, await HQ.archive[view](ctx, base + "/" + at, route.args.slice(1))];
    if (view === "seasons") return route.args[1] === "compare" ? compare(ctx) : list(ctx);
    return [top, one ? season1(ctx) : overview(ctx)];
  };
  const season = (people, ref) => people.flatMap((p) => p.seasons.filter((x) => x.ref === ref).map((x) => Object.assign({}, x, { id: p.id, pid: p.pid, face: p.face, name: p.name })));

  function ranked(ctx, m, people) {
    const key = m.key === "bf" ? "bfv" : m.key;
    return (people || ctx.people).filter((p) => p[key] != null && (m.key === "bf" ? p.w > 0 : p[key] !== 0 || m.way < 0) && (m.needs !== "bat" || p.b >= ctx.bat) && (m.needs !== "bowl" || p.bb >= ctx.bowl))
      .sort((a, b) => m.way * (b[key] - a[key]) || (m.key === "w" ? a.rc - b.rc : 0) || b.r - a.r || b.w - a.w);
  }
  const reason = (p, key) => ["avg", "sr"].includes(key) ? `${p.r} off ${p.b}` : ["econ", "bavg", "bsr"].includes(key) ? `${p.w} for ${p.rc}` : plural(p.m, "match", "matches");
  const person = (ctx, p, m, i) => link(ctx.L("player/" + encodeURIComponent(p.id)), { class: "row person" }, rank(i < 0 ? "" : i + 1), avatar(p), who(p.name, [p.team, reason(p, m.key)].filter(Boolean).join(", ")), value(best(p, m.key), m.unit));
  function boards(ctx) {
    const box = h("div"), draw = (g) => box.replaceChildren(h("div", { class: "boards" }, STATS[g][1].map(([key]) => { const m = METRIC[key], rows = ranked(ctx, m); return rows.length > 0 && h("section", null, h("div", { class: "block-head" }, h("h3", null, m.label), more(ctx.L("stats/" + key), "All")), h("div", { class: "list" }, rows.slice(0, 3).map((p, i) => person(ctx, p, m, i)))); }).filter(Boolean)));
    draw(0);
    return section(ctx.one ? "Season leaders" : "All-time leaders", null, h("div", { style: { "margin-bottom": "14px" } }, choice(STATS.map(([name], i) => [i, name]), 0, draw, "Kind of stat")), box);
  }
  const tiles = (rows) => h("div", { class: "tiles" }, rows.filter((x) => x[1] || x[1] === 0).map(([k, v, unit]) => h("div", { class: "tile" }, h("small", null, k), h("b", null, v), unit && h("small", null, unit))));
  const numbers = (ctx, got) => {
    const top = (key) => ranked(ctx, METRIC[key])[0], high = top("hs"), fig = top("bf"), sum = (k) => show(got.reduce((n, x) => n + (x[k] || 0), 0));
    return tiles([["Runs", sum("r")], ["Wickets", sum("w") !== "0" && sum("w")], ["Sixes", sum("s6")], ["Hundreds", sum("f100")], ["Highest score", high && best(high, "hs"), high && high.name], ["Best bowling", fig && fig.bf, fig && fig.name]]);
  };
  const played = (x) => x.players > 0;

  /* Everything the league has ever seen, on one page. */
  function overview(ctx) {
    const { d, L } = ctx, got = d.seasons.filter(played), now = d.seasons.find((x) => x.live), won = d.seasons.filter((x) => x.champion);
    return [h("div", { class: "board league-head" }, h("h1", null, d.label), h("p", null, [plural(d.seasons.length, "season"), ctx.people.length && plural(ctx.people.length, "player"), now && `${label(now)} is being played`].filter(Boolean).join(", ")), now && now.t && link("/t/" + now.t, { class: "board-more" }, `Go to ${label(now)}`, icon("right"))),
      got.length > 0 && numbers(ctx, got), HQ.archive.doors(ctx), HQ.archive.firsts(ctx, `/api/seasons/${ctx.league.key}/all`),
      won.length > 0 && section("Champions", more(L("seasons"), "Every season"), h("div", { class: "list" }, won.slice(0, 6).map((x) => link(L("", x.ref), { class: "row" }, who(x.champion.team || x.champion.player, label(x) + (x.runner_up ? `, beat ${x.runner_up.team || x.runner_up.player}` : "")), icon("right"))))),
      HQ.archive.latest(ctx, ctx.trades),
      d.titles.length > 0 && d.titles[0].n > ((d.titles[1] || { n: 1 }).n) && note(`${d.titles[0].team} have won it most: ${d.titles[0].n} titles.`),
      ctx.people.length > 0 ? boards(ctx) : empty("No figures yet", "They appear after the first match.")];
  }

  /* The same page for one season. */
  const prizes = (x) => [["Runners-up", x.runner_up], ["Orange Cap", x.orange_cap], ["Purple Cap", x.purple_cap], ["MVP", x.mvp], ...x.others.map((o) => [o.label, o])].filter((p) => p[1]);
  const prizeList = (x) => h("dl", { class: "prizes" }, prizes(x).map(([k, p]) => h("div", null, h("dt", null, k), h("dd", null, p.player || p.team, p.player && h("small", null, [p.team, p.value].filter(Boolean).join(", "))))));
  function season1(ctx) {
    const x = ctx.one;
    return [h("div", { class: "board league-head" }, h("p", null, `${ctx.d.label}${x.no ? "" : ", one tournament"}`), h("h1", null, label(x)),
        x.champion ? h("p", { class: "league-won" }, h("small", null, "Champions"), h("b", null, x.champion.team || x.champion.player)) : h("p", null, x.live ? "Being played now" : x.stage),
        x.t && link("/t/" + x.t, { class: "board-more" }, "Table, matches and scorecards", icon("right"))),
      played(x) && numbers(ctx, [x]), HQ.archive.doors(ctx), HQ.archive.firsts(ctx, `/api/seasons/${ctx.league.key}/${x.ref}`),
      prizes(x).length > 0 && section("Awards", null, h("div", { class: "panel" }, prizeList(x))),
      HQ.archive.latest(ctx, ctx.trades),
      x.xi.length > 0 && section("Team of the season", null, h("p", { class: "note" }, x.xi.join(", "))),
      ctx.people.length > 0 ? boards(ctx) : empty(x.done ? "No player figures" : x.stage, x.done ? "This season was recorded by hand, so only its results are known." : x.stage === "Cancelled" ? "" : "Figures appear after the first match."),
      played(x) && !x.t && note("Its tournament was deleted with the stats kept, so there are totals but no scorecards.")];
  }

  /* One stat, everybody. */
  function stats(ctx, key) {
    const m = METRIC[key] || METRIC.r, rows = ranked(ctx, m), list = h("div", { class: "list" });
    let n = 25;
    const draw = () => list.replaceChildren(...rows.slice(0, n).map((p, i) => person(ctx, p, m, i)), ...(rows.length > n ? [h("button", { type: "button", class: "row more", style: { width: "100%", "justify-content": "center" }, onclick: () => { n += 50; draw(); } }, "Show more")] : []));
    draw();
    const last = ctx.d.seasons.find((x) => x.t), need = m.needs === "bat" ? `Minimum ${ctx.bat} balls faced. ` : m.needs === "bowl" ? `Minimum ${ctx.bowl} balls bowled. ` : "";
    return [h("div", { class: "filters" }, select("Stat", STATS.map(([group, items]) => ({ group, items: items.map(([k, t]) => [k, t]) })), m.key, (v) => HQ.go(ctx.L("stats/" + v), { same: true }))),
      (ctx.one ? ctx.one.t : last) && h("div", { class: "actions evidence-entry" }, link(`/t/${ctx.one ? ctx.one.t : last.t}/stats/evidence`, { class: "btn soft" }, ctx.one ? "Advanced Stats" : `Advanced Stats · ${label(last)}`)),
      h("div", { class: "block-head" }, h("h1", null, m.label), h("small", { class: "muted" }, ctx.one ? label(ctx.one) : "All seasons")), need && note(need),
      rows.length ? list : empty("Nobody on this list yet", need || "It fills up as matches are played."),
      (ctx.one ? ctx.one.t : last) && h("div", { class: "actions" }, link(ctx.one ? `/t/${ctx.one.t}/stats/filter` : `/t/${last.t}/stats/filter/span.all`, { class: "btn soft" }, "Filter by result, pitch, phase and more"))];
  }

  function players(ctx) {
    let by = METRIC.r, text = "", n = 30;
    const list = h("div", { class: "list" });
    const draw = () => {
      const word = text.trim().toLowerCase(), order = ranked(ctx, by), place = new Map(order.map((p, i) => [p, i]));
      /* Everybody is here: those without a place on this list come after those with one. */
      const pool = [...order, ...ctx.people.filter((p) => !place.has(p)).sort((a, b) => b.r - a.r || b.w - a.w)].filter((p) => (p.name || "").toLowerCase().includes(word));
      list.replaceChildren(...pool.slice(0, n).map((p) => person(ctx, p, by, place.has(p) ? place.get(p) : -1)), ...(pool.length > n ? [h("button", { type: "button", class: "row more", style: { width: "100%", "justify-content": "center" }, onclick: () => { n += 50; draw(); } }, "Show more")] : []), ...(pool.length ? [] : [empty("Nobody found", word ? "Check the spelling, or try part of the name." : "Player figures appear after the first match.")]));
    };
    draw();
    return [h("h1", { class: "sr" }, "Players"), h("div", { class: "filters many" }, h("label", { class: "field" }, h("span", null, "Find a player"), h("input", { type: "search", placeholder: "Name", autocomplete: "off", oninput: (e) => { text = e.target.value; n = 30; draw(); } })),
      select("Rank by", STATS.map(([group, items]) => ({ group, items: items.map(([k, t]) => [k, t]) })), "r", (v) => { by = METRIC[v]; n = 30; draw(); })), list];
  }

  /* One player: the league career, then each season. */
  async function player(ctx, everyone, id, api) {
    const p = everyone.find((x) => x.id === id);
    if (!p) return empty("Player not found", "They may have been renamed.", link(ctx.L("players"), { class: "btn" }, "All players"));
    const name = (x) => x.no ? "S" + x.no : x.name, latest = [...p.seasons].reverse().find((x) => x.t && x.key), place = (key) => { const at = ranked({ bat: BAT, bowl: BOWL }, METRIC[key], everyone).indexOf(p); return at >= 0 && at < 50 ? HQ.ordinal(at + 1) + " all time" : null; };
    const lines = [...p.seasons.slice().reverse(), Object.assign({}, p, { no: null, name: "All seasons", t: null })];
    const season = ["Season", (x) => x.t && x.key ? link(`/t/${x.t}/p/${x.key}`, { class: "more" }, name(x)) : name(x)];
    return [h("div", { class: "league-player" }, avatar(p, "l"), h("div", null, h("h1", null, p.name), h("p", { class: "muted" }, `${p.team || ""}, ${plural(p.seasons.length, "season")} of ${ctx.d.label}`))),
      tiles([["Runs", show(p.r), place("r")], ["Average", show(p.avg, "avg")], ["Strike rate", show(p.sr, "sr")], ["Wickets", show(p.w), place("w")], ["Economy", show(p.econ, "econ")], ["Matches", show(p.m)]]),
      p.bi > 0 && section("Batting", null, grid([season, ["M", (x) => show(x.m)], ["Runs", (x) => show(x.r)], ["HS", (x) => best(x, "hs")], ["Avg", (x) => show(x.avg, "avg")], ["SR", (x) => show(x.sr, "sr")], ["50", (x) => show(x.f50)], ["100", (x) => show(x.f100)], ["4s", (x) => show(x.s4)], ["6s", (x) => show(x.s6)]], lines)),
      p.wi > 0 && section("Bowling", null, grid([season, ["M", (x) => show(x.m)], ["Wkts", (x) => show(x.w)], ["Best", (x) => x.bf || HQ.DASH], ["Econ", (x) => show(x.econ, "econ")], ["Avg", (x) => show(x.bavg, "bavg")], ["SR", (x) => show(x.bsr, "bsr")], ["3w", (x) => show(x.w3)], ["5w", (x) => show(x.w5)]], lines)),
      ctx.d.series && await HQ.archive.closer(ctx, api, p),
      section("Teams", null, h("p", { class: "note" }, p.seasons.slice().reverse().map((x) => `${name(x)}: ${x.team || "not recorded"}`).join(", "))),
      h("div", { class: "actions" }, latest && link(`/t/${latest.t}/p/${latest.key}`, { class: "btn soft" }, `Full page in ${name(latest)}`), link(ctx.L("players"), { class: "btn soft" }, "All players"))];
  }

  function teams(ctx, d) {
    const no = ctx.one && ctx.one.no, finish = (x) => x.title ? "Champions" : x.final ? "Runners-up" : x.playoff ? "Playoffs" : HQ.DASH;
    if (no) {
      const rows = d.teams.map((t) => Object.assign({ name: t.name }, t.seasons.find((x) => x.no === no))).filter((x) => x.no).sort((a, b) => b.title - a.title || b.final - a.final || (a.pos || 99) - (b.pos || 99));
      return rows.length ? [h("h1", null, `Teams in ${label(ctx.one)}`), h("div", { style: { "margin-top": "14px" } }, grid([["Team", (x) => h("span", null, x.name, finish(x) !== HQ.DASH && h("small", { class: "muted", style: { display: "block" } }, finish(x)))], ["Place", (x) => x.pos ? HQ.ordinal(x.pos) : HQ.DASH], ["Won", (x) => show(x.won)], ["Lost", (x) => show(x.lost)]], rows)), ctx.one.t && h("div", { class: "actions" }, link(`/t/${ctx.one.t}/table`, { class: "btn soft" }, "Full points table"))] : empty("No teams on record", "Teams appear once the season has squads or results.");
    }
    if (!d.teams.length) return empty("No teams yet", "Teams appear once a season has squads or results.");
    const facts = (t) => [["Win rate", t.rate != null && t.rate + "%"], ["Reached playoffs", t.playoffs > 0 && plural(t.playoffs, "time")], ["Longest winning run", t.streak > 0 && plural(t.streak, "match", "matches")], ["Most runs", t.runs && `${t.runs.name}, ${show(t.runs.v)}`], ["Most wickets", t.wickets && `${t.wickets.name}, ${show(t.wickets.v)}`]].filter((x) => x[1]);
    return [h("div", { class: "block-head" }, h("h1", null, "Teams"), more(ctx.L("captains"), "Captains")), h("div", { class: "seasons" }, d.teams.map((t, i) => h("details", { class: "season line" }, h("summary", null, rank(i + 1), who(t.name, [plural(t.n, "season"), t.finals && plural(t.finals, "final"), t.played && `won ${t.won} of ${t.played}`].filter(Boolean).join(", ")), value(t.titles, t.titles === 1 ? "title" : "titles")),
      h("dl", { class: "prizes" }, facts(t).map(([k, v]) => h("div", null, h("dt", null, k), h("dd", null, v)))),
      grid([["Season", (x) => "S" + x.no], ["Place", (x) => x.pos ? HQ.ordinal(x.pos) : HQ.DASH], ["Won", (x) => show(x.won)], ["Lost", (x) => show(x.lost)], ["Finish", finish]], t.seasons)))),
    note("Tap a team for its history. Win records count seasons whose match results are on record.")];
  }
  const captains = (ctx, d) => [h("div", { class: "block-head" }, h("h1", null, "Captains"), more(ctx.L("teams"), "Teams")), d.captains.length ? [h("div", { class: "list" }, d.captains.map((c, i) => h("div", { class: "row" }, rank(i + 1), who(c.name, `Won ${c.w} of ${c.m}, ${c.rate}%`), value(c.w, c.w === 1 ? "win" : "wins")))), note("Players named captain in a finished match, over every season.")] : empty("No captains on record", "They count from matches whose scorecard names the captain.")];

  /* Every season in a row, and two of them side by side. */
  const ways = (ctx, now) => h("div", { style: { "margin-bottom": "14px" } }, choice([["", "Every season"], ["compare", "Side by side"]], now, (v) => HQ.go(ctx.L("seasons" + (v ? "/" + v : "")), { same: true }), "What to show"));
  function list(ctx) {
    const { d, L } = ctx;
    return [h("h1", null, `${d.label}: seasons`), h("div", { style: { height: "14px" } }), ways(ctx, ""),
      h("div", { class: "seasons" }, d.seasons.map((x) => h("section", { class: "season open" }, link(L("", x.ref), { class: "season-head" }, who(label(x), [x.name !== label(x) && x.name, x.done ? when(x.ended) : x.stage].filter(Boolean).join(", ")), h("span", { class: "won" }, x.champion ? [h("small", null, "Champions"), h("b", null, x.champion.team || x.champion.player)] : x.live ? h("b", null, "Live") : null), icon("right")),
        prizes(x).length > 0 && prizeList(Object.assign({}, x, { others: [] }))))),
      d.titles.length > 0 && section("Most titles", null, h("div", { class: "list" }, d.titles.map((t, i) => h("div", { class: "row" }, rank(i + 1), who(t.team, t.seasons.join(", ")), value(t.n, t.n === 1 ? "title" : "titles")))))];
  }
  const prize = (x) => x && (x.player || x.team) ? h("span", null, x.player || x.team, x.player && x.value ? h("small", { class: "muted", style: { display: "block" } }, x.value) : null) : HQ.DASH;
  const ROWS = [["Champions", (x) => prize(x.champion)], ["Runners-up", (x) => prize(x.runner_up)], ["Orange Cap", (x) => prize(x.orange_cap)], ["Purple Cap", (x) => prize(x.purple_cap)], ["MVP", (x) => prize(x.mvp)],
    ["Players", (x) => show(x.players)], ["Runs", (x) => show(x.r)], ["Wickets", (x) => show(x.w)], ["Sixes", (x) => show(x.s6)], ["Fours", (x) => show(x.s4)], ["Fifties", (x) => show(x.f50)], ["Hundreds", (x) => show(x.f100)], ["Highest score", (x) => show(x.hs)], ["Strike rate", (x) => show(x.sr, "sr")], ["Economy", (x) => show(x.econ, "econ")]];
  function compare(ctx) {
    const pool = ctx.d.seasons.filter((x) => played(x) || x.champion);
    if (pool.length < 2) return [ways(ctx, "compare"), empty("Nothing to compare yet", "Two seasons can be compared once both have results.")];
    let left = pool[0], right = pool[1];
    const box = h("div"), draw = () => box.replaceChildren(grid([["", (r) => r[0]], [label(left), (r) => r[1](left), "l"], [label(right), (r) => r[1](right), "l"]], ROWS.filter((r, i) => i < 5 || played(left) || played(right)))), items = pool.map((x, i) => [i, label(x)]);
    draw();
    return [h("h1", { class: "sr" }, "Two seasons side by side"), ways(ctx, "compare"), h("div", { class: "filters" }, select("First", items, 0, (i) => { left = pool[i]; draw(); }), select("Second", items, 1, (i) => { right = pool[i]; draw(); })), box];
  }
})();
