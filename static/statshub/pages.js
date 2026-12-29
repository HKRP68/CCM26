/* Stats HQ: home, table, matches, media and guide. */
(function () {
  "use strict";
  const { h, s, icon, show, signed, plural, when, link, T, crest, avatar, picture, section, more, empty, note, segments, choice, select, person, form, matchRow, fixture, grid, asTable, get, pages } = HQ;
  const C = HQ.charts;

  /* ── Home ──────────────────────────────────────────────────────── */
  function topBoard(ov, live) {
    const t = ov.tournament, running = live.find((m) => m.fixture);
    if (running) return HQ.liveBoard(running);
    const all = ov.fixtures.map(fixture), done = all.filter((f) => f.status === "completed" && f.s1).sort((a, b) => (a.date < b.date ? -1 : 1)), last = done.at(-1);
    const next = all.find((f) => f.id === ov.next_fixture_id);
    if (last) {
      const final = t.champion && last.stage === "final";
      return h("div", { class: "board" }, h("p", { class: "board-title" }, h("b", null, final ? "The final" : "Latest result"), " · ", final ? last.venue : [last.stage === "league" ? `Match ${last.no}` : last.stage_label, last.venue].filter(Boolean).join(" at ")),
        HQ.boardHead(), [[last.t1, last.s1], [last.t2, last.s2]].map(([side, score]) => HQ.boardRow(side, score, { won: last.winner === side.id, lost: last.winner && last.winner !== side.id })),
        h("p", { class: "board-ball" }, last.result), link(T("m/" + last.id), { class: "board-more" }, "Full scorecard", icon("right")));
    }
    if (next) return h("div", { class: "board" }, h("p", { class: "board-title" }, h("b", null, "Opening match"), next.venue ? ` at ${next.venue}` : ""), HQ.boardHead(), HQ.boardRow(next.t1, null), HQ.boardRow(next.t2, null), link(T("m/" + next.id), { class: "board-more" }, "Match details", icon("right")));
    return null;
  }
  function fact(x, lead) {
    const target = x.player ? "p/" + x.player.key : x.match ? "m/" + x.match : x.team ? "team/" + x.team : "stats";
    return link(T(target), { class: "fact" + (lead ? " lead" : "") }, h("span", { class: "n" }, x.value, x.unit && h("small", null, x.unit)), lead && (x.player ? avatar(x.player, "l") : x.team && crest(HQ.teams[x.team], "l")), h("b", null, x.title), h("p", null, x.note));
  }
  const newsRow = (n) => link("/news/" + n.id, { class: "story" + (n.image ? "" : " plain") }, n.image && picture(n.image, ""), h("span", null, h("b", null, n.title), h("small", null, when(n.date))));

  pages.home = async (route, ov) => {
    const base = await get("/api/home"), t = ov.tournament, liveNow = ((base.live || {}).matches || []).filter((m) => m.tournament_id === t.id);
    const all = ov.fixtures.map(fixture), soon = HQ.toPlay(ov.fixtures).slice(0, 4), recent = all.filter((f) => f.status === "completed").sort((a, b) => (a.date < b.date ? 1 : -1)).slice(0, 4);
    const slot = h("div", { class: "live-slot", "data-t": t.id }, topBoard(ov, liveNow));
    const mine = (HQ.mine || []).filter((m) => m.t === t.id).map((m) => ov.table.find((r) => r.team_id === m.id)).filter(Boolean);
    const progress = t.status === "completed" ? (t.champion ? `${t.champion.name || t.champion} won it` : "Finished") : t.league_total ? `${t.league_played} of ${t.league_total} league matches played` : "";
    const stories = ov.stories.slice(0, 7);
    if (!ov.fixtures.length && !ov.teams.some((x) => x.played)) return [HQ.seasonStrip(t.id), slot, empty("Nothing played yet", "Scores, tables and stats appear here after the first match.", link(T("guide"), { class: "btn" }, "How it works"))];
    return [HQ.seasonStrip(t.id), slot,
      h("p", { class: "note" }, [t.kind_label, `${t.overs} overs a side`, plural(t.teams, "team"), progress].filter(Boolean).join(" · ")),
      mine.length > 0 && section(mine.length > 1 ? "Your teams" : "Your team", null, h("div", { class: "list" }, mine.map((r) => link(T("club/" + r.team_id), { class: "row" }, crest(HQ.teams[r.team_id]), h("span", { class: "who" }, h("b", null, r.name), h("small", null, r.qual_note ? r.qual_note.replace(r.name + ": ", "").replace(/^./, (c) => c.toUpperCase()) : `${r.won} won, ${r.lost} lost`)), h("span", { class: "val" }, h("b", null, HQ.ordinal(r.pos)), h("small", null, `${r.points} pts`)))))),
      stories.length > 0 && section(t.status === "completed" ? "The story of the season" : "The story so far", null, h("div", { class: "facts" }, stories.map((x, i) => fact(x, i === 0)))),
      h("div", { class: "cols even" },
        h("div", null,
          ov.table.length > 0 && section("Table", more(T("table"), "Full table"), h("div", { class: "list" }, (ov.group_tables.length ? ov.group_tables.flatMap((g) => g.rows.slice(0, 2)) : ov.table.slice(0, 4)).map((r) => link(T("team/" + r.team_id), { class: "row" }, h("span", { class: "rank" }, r.pos), crest(HQ.teams[r.team_id]), h("span", { class: "who" }, h("b", null, r.name), h("small", null, `${r.won} won, ${r.lost} lost, NRR ${signed(r.nrr)}`)), h("span", { class: "val" }, h("b", null, r.points), h("small", null, "pts")))))),
          soon.length > 0 && section("Coming up", more(T("matches/upcoming"), "Fixtures"), h("div", { class: "list" }, soon.map((f) => matchRow(f, liveNow)))),
          soon.length === 0 && recent.length > 0 && section("Results", more(T("matches"), "All matches"), h("div", { class: "list" }, recent.map((f) => matchRow(f))))),
        h("div", null,
          leaders(ov),
          ov.injuries.length > 0 && section("Injured", null, h("div", { class: "list" }, ov.injuries.map((i) => h("div", { class: "row" }, h("span", { class: "who" }, h("b", null, i.player_name), h("small", null, `${i.team}: ${i.injury_type}${i.how ? ", " + i.how : ""}`)), h("span", { class: "val" }, h("b", null, i.matches_remaining), h("small", null, i.matches_remaining === 1 ? "match out" : "matches out")))))),
          base.news.length > 0 && section("News", more(T("media/news"), "All news"), h("div", { class: "list" }, base.news.slice(0, 3).map(newsRow)))))];
  };
  function leaders(ov) {
    const boards = ov.leaders.filter((b) => b.rows.length);
    if (!boards.length) return null;
    const list = h("div", { class: "list" });
    const pick = (key) => { const b = boards.find((x) => x.key === key); list.replaceChildren(...b.rows.map((p, i) => person(p, show(p.v, key), b.unit, i + 1)), link(T("stats/board/" + key), { class: "row more", style: { "justify-content": "center" } }, "Full list", icon("right"))); };
    const names = { r: "Runs", w: "Wickets", mvp: "MVP", s6: "Sixes", sr: "Strike rate", econ: "Economy" };
    pick(boards[0].key);
    return section("Leaders", null, h("div", { style: { "margin-bottom": "10px" } }, choice(boards.map((b) => [b.key, names[b.key] || b.label]), boards[0].key, pick, "Leaderboard")), list);
  }

  /* ── Table ─────────────────────────────────────────────────────── */
  function standings(rows, cut, mine) {
    return grid([
      ["Team", (r) => link(T("team/" + r.team_id), { class: "cell" }, h("span", { class: "pos" }, r.pos), crest(HQ.teams[r.team_id], "s"), h("span", null, h("span", { class: "name" }, r.name), h("abbr", { class: "abbr", title: r.name, style: { "text-decoration": "none" } }, r.short), " ", r.qual && h("span", { class: "tag " + (r.qual === "Q" ? "q" : ""), title: r.qual === "Q" ? "Qualified" : "Eliminated" }, r.qual)))],
      ["P", (r) => r.played, null, "Played"], ["W", (r) => r.won, null, "Won"], ["L", (r) => r.lost, null, "Lost"],
      rows.some((r) => r.tied) && ["T", (r) => r.tied, null, "Tied"], rows.some((r) => r.no_result) && ["NR", (r) => r.no_result, null, "No result"],
      ["NRR", (r) => signed(r.nrr, 2), null, "Net run rate"], ["Pts", (r) => h("span", null, h("span", { class: "big" }, r.points), r.points_adjust ? "*" : ""), null, "Points"], ["Last five", (r) => form(r.form)]
    ].filter(Boolean), rows.map((r) => Object.assign({ $: [cut && r.pos === cut && rows.length > cut ? "cut" : "", mine.has(r.team_id) ? "mine" : ""].join(" ").trim() || null }, r)), { class: "grid standings" });
  }
  pages.table = async (route, ov) => {
    const t = ov.tournament, view = route.args[0] || "", mine = new Set((HQ.mine || []).map((m) => m.id));
    const knock = ov.fixtures.map(fixture).filter((f) => f.stage && f.stage !== "league" && f.stage !== "group");
    const raced = ov.race && ov.race.rounds.length > 1, rooms = (ov.rooms || []).length > 0;
    const bar = segments([[T("table"), "Standings", ""], raced && [T("table/race"), "Race", "race"], rooms && [T("table/spirit"), "Dressing rooms", "spirit"], ov.coaches && [T("coaches"), "Coaches", "coaches"], ov.pitches && [T("pitches"), "Pitches", "pitches"], [T("table/nrr"), "Net run rate", "nrr"], (knock.length || t.qualify) && [T("table/playoffs"), "Playoffs", "playoffs"]].filter(Boolean), view, "Table views");
    if (view === "spirit" && rooms) return [bar, HQ.club.rooms(ov)];
    if (!ov.table.length) return [bar, empty("No table yet", "It fills in as league matches are played.")];
    if (view === "race" && raced) return [bar, raceView(ov)];
    if (view === "nrr") {
      const rows = ov.table.slice().sort((a, b) => b.nrr - a.nrr), top = Math.max(...rows.map((r) => Math.abs(r.nrr)), 0.1);
      return [bar, h("div", { class: "cols" }, h("div", { class: "panel" }, rows.map((r) => link(T("team/" + r.team_id), { class: "split", title: r.name }, h("span", { style: { height: "auto" } }, r.short), h("span", null, r.nrr < 0 && h("i", { class: "neg", style: { width: (-r.nrr / top) * 100 + "%" } })), h("span", null, r.nrr > 0 && h("i", { class: "plus", style: { width: (r.nrr / top) * 100 + "%" } })), h("b", null, signed(r.nrr))))),
        h("div", null, note("Net run rate is runs scored per over minus runs conceded per over, across all league matches. It separates teams level on points."), h("div", { class: "actions" }, link(T("guide/calculator"), { class: "btn soft" }, "Open the calculator"))))];
    }
    if (view === "playoffs") return [bar, playoffs(ov, knock)];
    const tables = ov.group_tables.length ? ov.group_tables.map((g) => section(g.name, null, standings(g.rows, null, mine))) : [standings(ov.table, t.qualify, mine)];
    const race = ov.table.filter((r) => r.qual_note && r.qual !== "Q" && r.qual !== "E");
    return [bar, tables,
      note(t.qualify && !ov.group_tables.length ? `The line marks the top ${t.qualify}, who go through. ` : "", ov.table.some((r) => r.qual) ? "Q means qualified, E means eliminated. " : "", ov.points_footnote.length ? `* ${ov.points_footnote.join("; ")}.` : ""),
      t.status !== "completed" && race.length > 0 && section("What each team needs", null, h("div", { class: "list" }, race.map((r) => link(T("team/" + r.team_id), { class: "row" }, crest(HQ.teams[r.team_id]), h("span", null, r.qual_note)))))];
  };
  function raceView(ov) {
    const teams = ov.race.teams, own = (HQ.mine || []).find((m) => teams.some((t) => t.id === m.id));
    let chosen = own ? own.id : (ov.table[0] || teams[0]).team_id || teams[0].id;
    const box = h("div", { class: "panel" }), words = h("p", { class: "note" });
    const pick = (id) => { chosen = +id; sel.querySelector("select").value = chosen; draw(); };
    const sel = select("Follow", teams.map((t) => [t.id, t.name]), chosen, pick);
    function draw() {
      C.hideTip(); box.replaceChildren(C.race(ov.race, chosen, pick));
      const t = teams.find((x) => x.id === chosen), at = t.places.map((p) => p.pos), hi = Math.min(...at), lo = Math.max(...at);
      words.textContent = hi === lo ? `${t.name} have been ${HQ.ordinal(hi)} after every round.` : `${t.name} have been as high as ${HQ.ordinal(hi)} and as low as ${HQ.ordinal(lo)}. They are ${HQ.ordinal(at.at(-1))} now.`;
    }
    draw();
    return [h("div", { class: "filters" }, sel), box, words, asTable([["Team", (t) => t.name], ...ov.race.rounds.map((r, i) => ["R" + r, (t) => (t.places[i] || {}).pos || HQ.DASH])], teams)];
  }
  function playoffs(ov, knock) {
    const t = ov.tournament;
    if (!knock.length) {
      return [empty("Playoffs not drawn yet", `The top ${t.qualify} go through when the league stage ends.`, link(T("guide"), { class: "btn soft" }, "How the playoffs work")), section("In the places now", null, h("div", { class: "list" }, ov.table.slice(0, t.qualify).map((r) => link(T("team/" + r.team_id), { class: "row" }, h("span", { class: "rank" }, r.pos), crest(HQ.teams[r.team_id]), h("b", null, r.name)))))];
    }
    const stages = [...new Set(knock.map((f) => f.stage_label))];
    return h("div", { class: "bracket" }, stages.map((name) => h("section", null, h("h2", { style: { "margin-bottom": "8px" } }, name), h("div", { class: "list" }, knock.filter((f) => f.stage_label === name).map((f) => matchRow(f))))));
  }

  /* ── Matches ───────────────────────────────────────────────────── */
  let teamFilter = "";
  pages.matches = async (route, ov) => {
    const view = route.args[0] || "", t = ov.tournament, home = await get("/api/home"), live = ((home.live || {}).matches || []).filter((m) => m.tournament_id === t.id);
    if (teamFilter && !HQ.teams[teamFilter]) teamFilter = "";
    const list = h("div");
    const draw = () => {
      let rows = ov.fixtures.map(fixture).filter((f) => !teamFilter || f.t1.id === +teamFilter || f.t2.id === +teamFilter);
      if (view === "upcoming") rows = rows.filter((f) => f.status !== "completed"); else if (view === "results") rows = rows.filter((f) => f.status === "completed").reverse();
      if (!rows.length) return list.replaceChildren(empty(view === "upcoming" ? "No matches left to play" : "No matches here yet", teamFilter ? "Try another team." : view === "upcoming" ? "Every scheduled match has a result." : "Results appear as soon as a match ends."));
      const groups = []; let key = null;
      rows.forEach((f) => { const name = f.stage === "league" || !f.stage_label ? (f.round ? `Round ${f.round}` : "League") : f.stage_label; if (name !== key) { groups.push([name, []]); key = name; } groups.at(-1)[1].push(f); });
      list.replaceChildren(...groups.flatMap(([name, items]) => [h("h2", { class: "day" }, name), h("div", { class: "list" }, items.map((f) => matchRow(f, live)))]));
    };
    draw();
    const warm = view === "results" ? [] : ov.warmups || [];
    return [segments([[T("matches"), "All", ""], [T("matches/results"), "Results", "results"], [T("matches/upcoming"), "Upcoming", "upcoming"], ov.fixtures.some((f) => f.rivalry) && [T("rivals"), "🔥 Rivals", "rivals"]].filter(Boolean), view, "Match lists"),
      h("div", { class: "filters" }, select("Team", [["", "All teams"], ...ov.teams.map((x) => [x.id, x.name])], teamFilter, (v) => { teamFilter = v; draw(); })),
      warm.length > 0 && [h("h2", { class: "day" }, "Warm-up matches"), h("div", { class: "list" }, warm.map((f) => matchRow(f))), note("To play one, reply to the other owner in the group with the tournament command and the word warmup. Warm-ups count for nothing.")], list];
  };

  /* ── Media ─────────────────────────────────────────────────────── */
  const shot = (url, title, sub, shape) => h("button", { type: "button", class: "shot", onclick: () => HQ.view(url, title) }, picture(url, title, { class: "pic wait " + (shape || "") }), h("span", null, h("b", null, title), sub && h("small", null, sub)));
  pages.media = async (route, ov) => {
    const m = await get(T("media").replace("/t/", "/api/t/")), view = route.args[0] || "";
    const bar = segments([[T("media"), "All", ""], [T("media/matches"), "Scorecards", "matches"], [T("media/cards"), "Player cards", "cards"], m.boards.length > 0 && [T("media/posters"), "Posters", "posters"], m.xi.length > 0 && [T("media/xi"), "Best XI", "xi"], [T("media/posts"), "Channel posts", "posts"], [T("media/news"), "News", "news"], [T("media/logos"), "Badges", "logos"]].filter(Boolean), view, "Media types");
    const match = (x) => shot(x.cover, `${x.t1.name} v ${x.t2.name}`, x.result, "crop"), post = (p) => shot(p.url, p.caption || "Channel post", when(p.date), "crop"), card = (c) => shot(c.url, c.name, c.team);
    const wall = (items, wide) => h("div", { class: "wall" + (wide ? " wide" : "") }, items);
    const few = (rows, draw) => h("div", { class: "wall few" }, rows.slice(0, 4).map(draw));
    const gone = (what, text) => empty(`No ${what} yet`, text);
    /* The bot's own graphics: tap to see one, then save it or send it on. */
    const poster = (b) => h("button", { type: "button", class: "shot", onclick: () => HQ.view(b.url, `${ov.tournament.name}: ${b.label.toLowerCase()}`, T("media/posters")) }, h("span", { class: "pic tall" }, picture(b.url, b.label)), h("span", null, h("b", null, b.label)));
    if (view === "posters") return [bar, m.boards.length ? [wall(m.boards.map(poster)), note("Drawn in this tournament's own match graphics and redrawn as results come in. Ask the bot for any of them, like /poster or /form.")] : gone("posters", "They are drawn after the first finished match.")];
    if (view === "matches") return [bar, m.matches.length ? wall(m.matches.map(match)) : gone("scorecards", "A picture is made after every match.")];
    if (view === "posts") return [bar, m.posts.length ? wall(m.posts.map(post)) : gone("channel posts", "Graphics the tournament posts to its channel are kept here.")];
    if (view === "cards") return [bar, m.cards.length ? [wall(m.cards.map(card)), note("The twelve highest MVP scores in this tournament.")] : gone("player cards", "The best players' cards appear after the first match.")];
    if (view === "news") return [bar, m.news.length ? h("div", { class: "list" }, m.news.map(newsRow)) : gone("news", "Stories from the CMU desk appear here.")];
    if (view === "logos") return [bar, wall(m.logos.map((t) => link(T("team/" + t.id), { class: "shot" }, h("span", { class: "pic", style: { "min-height": "120px" } }, crest(t, "l")), h("span", null, h("b", null, t.name)))))];
    if (view === "xi" && m.xi.length) return [bar, h("div", { class: "cols" }, h("div", null, h("div", { class: "xi" }, m.xi.map((p) => link(T("p/" + p.key), { class: "row" }, avatar(p), h("span", { class: "who" }, h("b", null, p.name), h("small", null, `${p.captain ? "Captain, " : ""}${p.r} runs, ${p.w} wkts`))))), note("Picked on MVP points, with a balanced side: a wicket-keeper, batters, all-rounders and bowlers.")), shot("/media/xi/" + HQ.tid, "Team of the tournament", ov.tournament.name))];
    const parts = [
      m.boards.length > 0 && section("Posters", more(T("media/posters"), "All"), few(m.boards, poster)),
      m.honours.length > 0 && section("Honours", null, h("div", { class: "list" }, m.honours.map(honour))),
      m.matches.length > 0 && section("Scorecards", more(T("media/matches"), "All"), few(m.matches, match)),
      m.cards.length > 0 && section("Player cards", more(T("media/cards"), "All"), few(m.cards, card)),
      m.posts.length > 0 && section("From the channel", more(T("media/posts"), "All"), few(m.posts, post)),
      m.news.length > 0 && section("News", more(T("media/news"), "All"), h("div", { class: "list" }, m.news.slice(0, 4).map(newsRow)))].filter(Boolean);
    return [bar, parts.length ? parts : gone("pictures", "Scorecards, player cards and news collect here once matches are played.")];
  };
  const honour = (x) => h("div", { class: "row" }, x.tid ? crest(HQ.teams[x.tid]) : null, h("span", { class: "who" }, h("b", null, x.player || x.team), h("small", null, x.label + (x.player && x.team ? `, ${x.team}` : ""))), x.value && h("b", null, x.value));

  pages.article = async (route) => {
    const a = await get("/api/news/" + route.args[0]);
    return h("article", { class: "article" }, a.image && picture(a.image, ""), h("h1", null, a.title), h("p", { class: "muted" }, [a.author, when(a.date)].filter(Boolean).join(", ")), h("div", { class: "body" }, a.body));
  };

  /* ── Guide ─────────────────────────────────────────────────────── */
  const TERMS = [["Average", "Runs divided by times out, or runs conceded divided by wickets. Not outs lift a batting average."], ["Strike rate", "Batting: runs per 100 balls. Bowling: balls per wicket."], ["Economy", "Runs conceded per over."], ["Net run rate", "Runs scored per over minus runs conceded per over in the league. A team bowled out is counted as using its full overs."],
    ["Powerplay, middle, death", "The start, middle and end of an innings. In 20 overs: 1 to 6, 7 to 15 and 16 to 20. Shorter games scale this down."], ["Dot ball %", "Share of balls with no run."], ["Runs in boundaries", "Share of a batter's runs that came in fours and sixes."], ["Percentile", "Share of the tournament's qualified players this player is level with or ahead of."]];
  pages.guide = async (route, ov) => {
    const g = await get(`/api/t/${HQ.tid}/guide`), view = route.args[0] || "", m = g.mvp;
    const bar = segments([[T("guide"), "How it works", ""], [T("guide/calculator"), "NRR calculator", "calculator"], [T("guide/terms"), "Stat terms", "terms"], [T("guide/bot"), "Bot commands", "bot"]], view, "Guide");
    const q = (title, ...body) => h("details", null, h("summary", null, title), ...body);
    if (view === "calculator") return [bar, calculator(ov)];
    if (view === "terms") return [bar, h("div", { class: "panel guide" }, h("dl", null, TERMS.map(([a, b]) => h("div", null, h("dt", null, a), h("dd", null, b)))))];
    if (view === "bot") return [bar, note("Send these to the main CricMaster Ultra bot, in the tournament's group."), h("div", { class: "list", style: { "margin-top": "12px" } }, g.commands.map((c) => h("div", { class: "row" }, h("code", null, c.cmd), h("span", null, c.text))))];
    const pts = g.points, theme = HQ.store.get("theme") || "dark";
    const first = q("How the league works", h("p", null, g.layout, ` Matches are ${g.overs} overs a side.`), h("p", null, `A win is worth ${plural(pts.win, "point")}, a tie ${pts.tie}, no result ${pts.nr} and a loss ${pts.loss}.`)); first.open = true;
    return [bar, h("div", { class: "guide" }, first,
      q("How the table is ordered", h("p", null, g.tiebreak ? `${g.tiebreak}, in that order.` : "Points, then net run rate."), h("p", null, link(T("guide/calculator"), { class: "more" }, "Work out a net run rate", icon("right")))),
      g.knockout && q("Playoffs", h("p", null, g.knockout)),
      g.squad.length > 0 && q("Squad rules", g.squad.map((x) => h("p", null, x))),
      g.injuries && q("Injuries", h("p", null, "Players can be hurt in a match and miss the next ones. The current list is on the home page and on each team's page.")),
      q("Who counts on the leaderboards", h("p", null, `Strike rates need ${g.min_bat} balls faced. Economy rates need ${g.min_bowl} balls bowled. Other lists have no minimum.`)),
      q("How MVP points are earned", grid([["For", (r) => r[0]], ["Points", (r) => r[1]]], [["Each run", 1], ["Each four", "+" + m.four], ["Each six", "+" + m.six], ["Reaching 50", "+" + m.fifty], ["Reaching 100", "+" + m.hundred], ["Fast scoring", `up to +${m.sr[1]}`], ["Each wicket", m.wicket], ["Three wickets", "+" + m.three], ["Five wickets", "+" + m.five], [`Economy under ${m.economy.toFixed(1)}`, "+2 an over for each run saved"], [`Economy over ${m.economy.toFixed(1)}`, "taken off the same way"], ["Playing in a win", "+" + m.win], ["Player of the Match", "+" + m.potm]])),
      q("Where these figures come from", h("p", null, "Every figure is worked out from saved match scorecards, and updates a few seconds after a match ends. Over-by-over charts, phases and head-to-heads need the ball-by-ball record, which older or simulated matches may not have.")),
      q("Display", h("p", { style: { "margin-bottom": "8px" } }, "Colours"), choice([["dark", "Night"], ["light", "Ice"], ["auto", HQ.tg ? "Match Telegram" : "Match my device"]], theme, HQ.setTheme, "Colours"), h("p", null)))];
  };
  function calculator(ov) {
    const full = ov.tournament.overs, val = { f: 160, fo: String(full), a: 150, ao: String(full), fout: false, aout: false }, out = h("div", { "aria-live": "polite" });
    const balls = (text) => { const m = /^(\d+)(?:\.([0-5]))?$/.exec(String(text).trim()); return m ? +m[1] * 6 + +(m[2] || 0) : null; };
    const draw = () => {
      const x = val.fout ? full * 6 : balls(val.fo), y = val.aout ? full * 6 : balls(val.ao);
      if (!x || !y || isNaN(val.f) || isNaN(val.a)) return out.replaceChildren(h("p", { class: "muted" }, "Enter overs like 18.4, with balls from 0 to 5."));
      const up = (val.f * 6) / x, down = (val.a * 6) / y;
      out.replaceChildren(h("div", { class: "board" }, h("p", { class: "board-title" }, "Net run rate"), HQ.plates(signed(up - down, 3)), h("p", { class: "sr" }, signed(up - down, 3)), h("div", { class: "board-foot" }, h("span", null, "Scored at ", h("b", null, up.toFixed(2)), " an over"), h("span", null, "Conceded at ", h("b", null, down.toFixed(2)), " an over"))));
    };
    const field = (label, key, mode) => h("label", { class: "field" }, h("span", null, label), h("input", { value: val[key], inputmode: mode || "numeric", oninput: (e) => { val[key] = mode ? e.target.value : e.target.value === "" ? NaN : +e.target.value; draw(); } }));
    const tick = (label, key) => h("label", { style: { display: "flex", gap: "8px", "align-items": "center", "min-height": "44px" } }, h("input", { type: "checkbox", onchange: (e) => { val[key] = e.target.checked; draw(); } }), label);
    draw();
    return h("div", { class: "cols even" }, h("div", null, h("div", { class: "panel" }, h("h3", null, "Runs scored"), h("div", { class: "filters" }, field("Runs", "f"), field("Overs", "fo", "decimal")), tick("Bowled out", "fout")),
      h("div", { class: "panel" }, h("h3", null, "Runs conceded"), h("div", { class: "filters" }, field("Runs", "a"), field("Overs", "ao", "decimal")), tick("Bowled them out", "aout"))),
      h("div", null, h("div", { style: { "margin-top": "14px" } }, out), note(`A side that is bowled out is counted as facing all ${full} overs. For a whole season, add up every league match before you enter it.`)));
  }

  /* ── No tournament yet ─────────────────────────────────────────── */
  pages.none = async () => empty("No tournaments to show", "When a tournament starts, its table, matches and stats appear here.");
})();
