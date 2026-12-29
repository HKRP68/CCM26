/* Stats HQ: one player, one team, one match. */
(function () {
  "use strict";
  const { h, icon, DASH, show, signed, plural, when, link, T, crest, avatar, picture, section, more, empty, note, segments, form, grid, asTable, get, pages, best, matchRow } = HQ;
  const C = HQ.charts, api = (rest) => `/api/t/${HQ.tid}/${rest}`;
  const share = (path, text) => h("button", { type: "button", class: "btn soft", onclick: () => HQ.share(path, text) }, icon("share"), "Share");
  const PHASE = { pp: "Powerplay", mid: "Middle overs", dth: "Death overs" };

  /* ── Player ────────────────────────────────────────────────────── */
  pages.p = async (route, ov) => {
    const key = route.args[0], [x, d] = await Promise.all([get(api("player/" + key)), get(api("players"))]);
    const p = x.player, batted = p.bi > 0, bowled = p.wi > 0, bowlFirst = p.mvp_bowl > p.mvp_bat, view = route.args[1] || "";
    const metric = Object.fromEntries(d.metrics.map((m) => [m.key, m]));
    const boards = [["r", "run-scorers"], ["w", "wicket-takers"], ["mvp", "MVP table"], ["s6", "six-hitters"]].map(([k, name]) => { const rows = HQ.ranked(d, metric[k]), i = rows.findIndex((q) => q.key === p.key); return i >= 0 && [HQ.places(rows, k)[i], name]; }).filter(Boolean).sort((a, b) => a[0] - b[0]);
    const hang = (list) => h("div", { class: "hung" }, list.map(([v, label]) => h("div", null, h("b", null, v), h("small", null, label))));
    const bat = [[show(p.r), "runs"], [p.avg == null ? DASH : p.avg.toFixed(1), "average"], [p.sr == null ? DASH : Math.round(p.sr), "strike rate"], [best(p, "hs"), "highest"]], bowl = [[show(p.w), "wickets"], [p.econ == null ? DASH : p.econ.toFixed(1), "economy"], [p.bavg == null ? DASH : p.bavg.toFixed(1), "average"], [show(p.bf), "best"]];
    const hero = h("div", { class: "hero" }, h("div", { class: "hero-top" }, avatar(p, "l"), h("div", null, h("h1", null, p.name), h("p", null, p.tid ? link(T("team/" + p.tid), { class: "under" }, p.team) : p.team), h("p", null, [p.role, p.hand && `${p.hand}-hand bat`, p.w || p.bb ? p.style : null, p.country, p.ovr && `rated ${p.ovr}`].filter(Boolean).join(", ")))),
      batted || !bowled ? hang(bat) : null, bowled ? hang(bowl) : null);
    const bar = segments([[T(`p/${key}`), "Overview", ""], [T(`p/${key}/innings`), "Match by match", "innings"], [T(`p/${key}/splits`), "Splits", "splits"], x.career && x.career.seasons.length > 0 && [T(`p/${key}/career`), "Career", "career"], p.pid && [T(`p/${key}/card`), "Card", "card"]].filter(Boolean), view, "Player views");
    let body;
    if (view === "innings") body = log(x);
    else if (view === "splits") body = splits(x);
    else if (view === "career" && x.career) body = career(x.career, key);
    else if (view === "card" && p.pid) body = h("div", { class: "panel", style: { "max-width": "420px" } }, picture("/media/card/" + p.pid, `${p.name}'s player card`));
    else body = [
      boards.length > 0 && h("p", { class: "note", style: { margin: "0 0 18px" } }, `${HQ.ordinal(boards[0][0])} on the ${boards[0][1]}${boards[1] ? `, ${HQ.ordinal(boards[1][0])} on the ${boards[1][1]}` : ""}. `, p.potm ? `Player of the Match ${p.potm === 1 ? "once" : p.potm === 2 ? "twice" : p.potm + " times"}.` : ""),
      h("div", { class: "cols even" }, h("div", null, batted && (bowlFirst ? null : runs(x)), bowled && wickets(x), batted && bowlFirst && runs(x)), standing(p, d, metric)),
      h("div", { class: "actions" }, link(T(`stats/compare/${key}`), { class: "btn soft" }, icon("swap"), "Compare"), link(T("stats/guru/" + HQ.packQuestion({ kind: batted || !p.w ? "bat" : "bowl", player: x.slug, by: "opponent" })), { class: "btn soft" }, "Split these figures"), share(T("p/" + key), `${p.name}: ${batted ? `${p.r} runs` : ""}${batted && p.w ? ", " : ""}${p.w ? `${p.w} wickets` : ""}`))];
    return [hero, bar, body];
  };
  const runs = (x) => x.bat.length > 0 && section("Runs each innings", null, h("div", { class: "panel" }, C.innings(x.bat, "r", (r) => [`${r.r}${r.out ? "" : "*"} off ${r.b}`, [r.opp && `v ${r.opp.name}`, `${r.s4} fours, ${r.s6} sixes`].filter(Boolean)], { label: "Runs in each innings", floor: 30, text: (r) => r.r + (r.out ? "" : "*") })));
  const wickets = (x) => x.bowl.length > 0 && section("Wickets each match", null, h("div", { class: "panel" }, C.innings(x.bowl, "w", (r) => [`${r.w} for ${r.rc}`, [r.opp && `v ${r.opp.name}`, `${HQ.overs(r.b)} overs`].filter(Boolean)], { label: "Wickets in each match", floor: 3, tone: 2, text: (r) => `${r.w}/${r.rc}` })));
  /* Where they stand among everyone who qualifies. */
  function standing(p, d, metric) {
    const rows = ["r", "avg", "sr", "bdp", "dtp", "w", "econ", "bsr", "wdp", "mvp"].map((key) => {
      const m = metric[key], pool = HQ.ranked(d, m); if (pool.length < 5 || !pool.some((q) => q.key === p.key)) return null;
      const beat = pool.filter((q) => (m.better < 0 ? q[key] >= p[key] : q[key] <= p[key])).length - 1;
      return [m, Math.round((beat / (pool.length - 1)) * 100)];
    }).filter(Boolean);
    return rows.length > 0 && section("Against the rest", null, h("div", { class: "panel bars" }, rows.map(([m, v]) => h("div", { class: "pct" }, h("span", null, m.label, " ", h("span", { class: "muted" }, best(p, m.key))), h("b", null, v), h("div", { class: "track" }, h("i", { style: { width: Math.max(2, v) + "%" } }))))), note("Percentile among the tournament's qualified players: 90 means better than 90% of them. For economy and dot balls faced, low figures score high."));
  }
  function log(x) {
    const rows = new Map();
    x.bat.forEach((r) => rows.set(r.match, Object.assign({}, r, { bat: r })));
    x.bowl.forEach((r) => rows.set(r.match, Object.assign({}, r, rows.get(r.match), { bowl: r })));
    const list = [...rows.values()].sort((a, b) => (a.date < b.date ? 1 : -1));
    if (!list.length) return empty("No innings yet", "This player hasn't batted or bowled in this tournament.");
    return grid([["Match", (r) => link(T("m/" + r.match), { class: "cell" }, crest(r.opp, "s"), h("span", null, `v ${r.opp ? r.opp.short : "?"}`, h("small", null, when(r.date))))], ["", (r) => form([r.res])], ["Batting", (r) => r.bat ? `${r.bat.r}${r.bat.out ? "" : "*"} (${r.bat.b})` : DASH, "strong"], ["4s", (r) => r.bat ? r.bat.s4 : DASH], ["6s", (r) => r.bat ? r.bat.s6 : DASH], ["Bowling", (r) => r.bowl ? `${r.bowl.w}/${r.bowl.rc}` : DASH], ["Overs", (r) => r.bowl ? HQ.overs(r.bowl.b) : DASH], ["Ground", (r) => r.venue || DASH, "l"]], list);
  }
  function splits(x) {
    const p = x.player, parts = Object.keys(PHASE).filter((k) => p["b_" + k] || p["w_" + k]);
    const count = (title, rows) => rows.length > 0 && section(title, null, h("div", { class: "panel bars" }, rows.map((r) => h("div", { class: "bar" }, h("span", null, r.name), h("b", null, r.n), h("div", { class: "track" }, h("i", { style: { width: (r.n / Math.max(...rows.map((q) => q.n))) * 100 + "%" } }))))));
    const table = (title, rows) => rows.length > 0 && section(title, null, grid([[title === "Win or lose" ? "Result" : "", (r) => r.name], ["Mat", (r) => r.m], ["Runs", (r) => r.b ? r.r : DASH], ["Avg", (r) => show(r.avg, "avg")], ["SR", (r) => show(r.sr, "sr")], ["Wkts", (r) => r.bb ? r.w : DASH], ["Econ", (r) => show(r.econ, "econ")]], rows));
    const duel = (title, rows, who) => rows.length > 0 && section(title, null, grid([[who, (r) => link(T("p/" + r.rival.key), null, r.rival.name)], ["Runs", (r) => r.r], ["Balls", (r) => r.b], ["Out", (r) => r.w], ["SR", (r) => show(r.sr, "sr")], ["4s", (r) => r.s4], ["6s", (r) => r.s6]], rows));
    const body = [
      parts.length > 0 && section("Parts of the innings", null, grid([["", (k) => PHASE[k]], ["Runs", (k) => show(p["r_" + k])], ["Balls", (k) => show(p["b_" + k])], ["SR", (k) => show(p["sr_" + k], "sr")], ["Bowled", (k) => p["w_" + k] ? HQ.overs(p["w_" + k]) : DASH], ["Wkts", (k) => p["w_" + k] ? p["wk_" + k] : DASH], ["Econ", (k) => show(p["ec_" + k], "econ")]], parts)),
      x.styles.length > 0 && section("Against pace and spin", null, grid([["", (r) => r.name], ["Runs", (r) => r.r], ["Balls", (r) => r.b], ["Out", (r) => r.out], ["SR", (r) => show(r.sr, "sr")], ["Avg", (r) => show(r.avg, "avg")], ["Dot %", (r) => show(r.dots)]], x.styles)),
      duel("Bowlers faced", x.faced, "Bowler"), duel("Batters bowled to", x.bowled, "Batter"),
      h("div", { class: "cols even" }, count("How they get out", x.exits), count("How they take wickets", x.takes)),
      table("Opponents", x.opponents), table("Grounds", x.venues), table("Pitches", x.pitches), table("Win or lose", x.results)].filter(Boolean);
    return body.length ? body : empty("No splits yet", "They need at least one finished match.");
  }
  function career(c, key) {
    const cols = [["Tournament", (r) => r.t ? link(`/t/${r.t}/p/${r.key || key}`, { class: "cell" }, h("span", null, r.name, h("small", null, r.team))) : h("span", null, r.name, r.team && h("small", null, r.team))], ["Mat", (r) => r.m], ["Runs", (r) => show(r.r)], ["HS", (r) => best(r, "hs")], ["Avg", (r) => show(r.avg, "avg")], ["SR", (r) => show(r.sr, "sr")], ["50s", (r) => r.f50], ["100s", (r) => r.f100], ["Wkts", (r) => show(r.w)], ["Best", (r) => show(r.bf)], ["Econ", (r) => show(r.econ, "econ")]];
    return [grid(cols, [...c.seasons, Object.assign({ name: "Total", $: "total" }, c.total)]), note(`${plural(c.tournaments, "tournament")} of this kind. Saved seasons are included.`)];
  }

  /* ── Team ──────────────────────────────────────────────────────── */
  pages.team = async (route, ov) => {
    const id = route.args[0], x = await get(api("team/" + id)), t = x.team, view = route.args[1] || "", row = ov.table.find((r) => r.team_id === t.id), rec = x.record;
    const won = (r) => `${r.w} of ${r.m}`;
    const hero = HQ.club.coat(t, [t.manager && `Run by ${t.manager}`, t.stadium].filter(Boolean).join(", "),
      row && [[HQ.ordinal(row.pos), "place"], [row.points, "points"], [`${rec.w}-${rec.l}`, "won, lost"], [signed(row.nrr, 2), "net run rate"]]);
    const bar = segments([[T(`team/${id}`), "Overview", ""], x.room && [T(`team/${id}/room`), "Dressing room", "room"], [T(`team/${id}/squad`), "Squad", "squad"], [T(`team/${id}/results`), "Results", "results"], [T(`team/${id}/rivals`), "Opponents", "rivals"]].filter(Boolean), view, "Team views");
    const next = HQ.toPlay(ov.fixtures, t.id), hurt = ov.injuries.filter((i) => i.team === t.name);
    if (view === "room" && x.room) return [hero, bar, HQ.club.room(x.room)];
    if (view === "squad") return [hero, bar, x.roster.length ? grid([["Player", (p) => p.key ? link(T("p/" + p.key), { class: "cell" }, avatar(p, "s"), h("span", null, p.name, h("small", null, p.role))) : h("span", { class: "cell" }, avatar(p, "s"), h("span", null, p.name, h("small", null, p.role)))], x.roster.some((p) => p.ovr) && ["Rating", (p) => show(p.ovr)], ["Mat", (p) => show(p.m)], ["Runs", (p) => show(p.r)], ["Wkts", (p) => show(p.w)]].filter(Boolean), x.roster) : empty("No squad listed", "It appears when the team is picked.")];
    if (view === "results") return [hero, bar, next.length > 0 && section("Still to play", null, h("div", { class: "list" }, next.map((f) => matchRow(f)))), x.results.length > 0 ? section("Results", null, h("div", { class: "list" }, x.results.map((f) => matchRow(f)))) : empty("No results yet", "This team hasn't finished a match.")];
    if (view === "rivals") return [hero, bar, x.rivals.length ? grid([["Team", (r) => link(T("team/" + r.id), { class: "cell" }, crest(r, "s"), h("span", null, r.name))], ["Mat", (r) => r.m], ["Won", (r) => r.w], ["Lost", (r) => r.l], ["Tied", (r) => r.t]], x.rivals) : empty("No opponents yet", "This team hasn't finished a match."), x.venues.length > 0 && section("Grounds", null, grid([["Ground", (r) => r.name], ["Mat", (r) => r.m], ["Won", (r) => r.w], ["Lost", (r) => r.l]], x.venues))];
    if (!rec.m) return [hero, bar, empty("No matches yet", "This team's figures appear after its first match."), HQ.coaches.show(x.staff), HQ.ground.show(x.ground), next.length > 0 && section("First up", null, h("div", { class: "list" }, next.slice(0, 1).map((f) => matchRow(f))))];
    const sc = x.scoring, phases = Object.keys(PHASE).filter((k) => x.phases.bat && x.phases.bowl && x.phases.bat[k] && x.phases.bat[k].b && x.phases.bowl[k] && x.phases.bowl[k].b);
    const pair = (list) => h("div", { class: "pair" }, list.map(([k, v]) => h("div", null, h("b", null, v == null ? DASH : v), h("small", null, k))));
    return [hero, bar,
      HQ.club.need(x.stands, ov.tournament), HQ.coaches.show(x.staff), HQ.ground.show(x.ground),
      h("div", { class: "cols even", style: { "margin-top": "18px" } }, h("div", null,
        section("Form", null, h("div", { class: "list" }, x.results.slice(0, 5).map((f) => matchRow(f))), h("div", { class: "actions" }, link(T(`team/${id}/results`), { class: "btn soft" }, "All results"), link(T(`stats/whatif/${id}`), { class: "btn soft" }, "What happens when…"), share(T("team/" + id), t.name)))),
      h("div", null,
        section("Scoring", null, h("div", { class: "panel" }, pair([["average score", sc.avg], ["average against", sc.against], ["highest", sc.high], ["lowest", sc.low], ["won batting first", won(x.batting_first)], ["won chasing", won(x.chasing)]]))),
        phases.length > 0 && section("Runs an over", null, h("div", { class: "panel" }, C.legend([["Scored", 1], ["Conceded", 2]]), h("div", { class: "versus" }, phases.map((k) => HQ.vs(PHASE[k], x.phases.bat[k].rr, x.phases.bowl[k].rr, 0, "econ")))), note("From matches with a ball-by-ball record.")))),
      h("div", { class: "cols even" }, x.batters.length > 0 && section("Most runs", null, h("div", { class: "list" }, x.batters.slice(0, 5).map((p, i) => HQ.person(p, p.v, "runs", i + 1, `Average ${show(p.avg, "avg")}, strike rate ${show(p.sr, "sr")}`)))), x.bowlers.length > 0 && section("Most wickets", null, h("div", { class: "list" }, x.bowlers.slice(0, 5).map((p, i) => HQ.person(p, p.v, "wkts", i + 1, `Best ${show(p.bf)}, economy ${show(p.econ, "econ")}`))))),
      hurt.length > 0 && section("Injured", null, h("div", { class: "list" }, hurt.map((i) => h("div", { class: "row" }, h("span", { class: "who" }, h("b", null, i.player_name), h("small", null, i.injury_type)), h("span", null, plural(i.matches_remaining, "match", "matches")))))),
      next.length > 0 && section("Next match", null, h("div", { class: "list" }, next.slice(0, 1).map((f) => matchRow(f))))];
  };

  /* ── Match ─────────────────────────────────────────────────────── */
  pages.m = async (route, ov) => {
    const id = route.args[0], x = await get(api("match/" + id), HQ.refresh), m = HQ.fixture(x.head), view = route.args[1] || "", live = x.live && Object.assign({}, x.live, { fixture: +id });
    const place = [m.stage === "league" ? `Match ${m.no}${m.round ? `, round ${m.round}` : ""}` : m.stage_label, m.match_id && `Game #${m.match_id}`, m.venue, m.pitch && `${m.pitch} pitch`, m.day, when(m.date)].filter(Boolean).join(" · ");
    if (m.status !== "completed") {
      const pick = (t) => ov.table.find((r) => r.team_id === t.id) || {}, a = pick(m.t1), b = pick(m.t2);
      const past = m.t1.id && m.t2.id && !live ? await get(api(`rivals/${m.t1.id}/${m.t2.id}`)).catch(() => null) : null;
      return [h("div", { class: "live-slot", "data-m": id }, live ? HQ.liveBoard(live) : h("div", { class: "board" }, h("p", { class: "board-title" }, h("b", null, m.status === "live" ? "About to start" : m.locked ? HQ.opening(m) : "Not played yet")), HQ.boardHead(), HQ.boardRow(m.t1, null), HQ.boardRow(m.t2, null))),
        note(place), m.hot && h("p", { class: "ribbon hot" }, "🔥 Rivalry match"), past && past.met > 0 && h("p", { class: "note" }, link(T(`rivals/${m.t1.id}/${m.t2.id}`), null, `${past.lead}. See all their matches.`)), ...(past ? HQ.watch(past) : []), live && h("div", { class: "live-cards" }, liveCards(live)),
        a.team_id && b.team_id && a.played + b.played > 0 && section("How they compare", null, h("div", { class: "panel" }, C.legend([[m.t1.name, 1], [m.t2.name, 2]]), h("div", { class: "versus" }, HQ.vs("Points", a.points, b.points), HQ.vs("Won", a.won, b.won), HQ.vs("Net run rate", a.nrr, b.nrr, 1, "avg")))),
        x.meetings && x.meetings.length > 0 && section("Earlier this tournament", null, h("div", { class: "list" }, x.meetings.map((f) => matchRow(f))))];
    }
    const top = h("div", { class: "board" }, h("p", { class: "board-title" }, place), HQ.boardHead(), [[m.t1, m.s1], [m.t2, m.s2]].map(([t, s]) => HQ.boardRow(t, s, { won: m.winner === t.id, lost: m.winner && m.winner !== t.id })), h("p", { class: "board-ball" }, h("b", null, m.result)),
      x.potm && h("div", { class: "board-foot" }, h("span", null, "Player of the Match ", h("b", null, x.potm.name), x.potm.team ? `, ${x.potm.team}` : "")));
    const ids = m.match_id && h("div", { class: "match-id" }, h("span", null, "Game ID ", h("b", null, m.match_id)), m.simulated && h("span", { class: "muted" }, "Simulated"),
      h("button", { type: "button", class: "chip", onclick: () => HQ.copy(String(m.match_id), "Game ID copied") }, "Copy ID"), h("button", { type: "button", class: "chip", onclick: () => HQ.share(T("m/" + id), `Game #${m.match_id}: ${m.t1.name} v ${m.t2.name}`) }, "Share scorecard"));
    const prog = x.progress && x.progress.innings.filter((i) => i.overs.length), some = prog && prog.length;
    const bar = segments([[T(`m/${id}`), "Scorecard", ""], some && [T(`m/${id}/charts`), "Over by over", "charts"], some && [T(`m/${id}/stands`), "Partnerships", "stands"], x.cards.length > 0 && [T(`m/${id}/pictures`), "Pictures", "pictures"]].filter(Boolean), view, "Match views");
    const foot = h("div", { class: "actions" }, share(T("m/" + id), m.result || `${m.t1.name} v ${m.t2.name}`));
    if (view === "pictures" && x.cards.length) return [top, ids, bar, h("div", { class: "wall wide" }, x.cards.map((c) => h("button", { type: "button", class: "shot", onclick: () => HQ.view(c.url, c.label) }, picture(c.url, c.label), h("span", null, c.label))))];
    if (some) prog.forEach((i) => { const t = Object.values(HQ.teams).find((q) => q.name === i.team); i.short = t ? t.short : i.team; i.of = ov.tournament.overs; });
    if (view === "charts" && some) {
      const high = Math.max(...prog.flatMap((i) => i.overs.map((o) => o.r)), 6), key = C.legend(prog.map((i, n) => [i.team, n + 1]));
      const parts = Object.keys(PHASE).filter((k) => ["first", "second"].every((n) => x.phases[n] && x.phases[n][k] && x.phases[n][k].b));
      const c = x.chance, odds = c && { title: "Win chance", colour: 1, unit: "%", x: c.points.map((p) => p[0]), short: c.points.map((p) => p[0].replace(/^(\d)\w+ inns, over /, "$1: ")), series: [{ name: c.team, values: c.points.map((p) => p[1]) }] };
      return [top, ids, bar, section("Run chase", null, h("div", { class: "panel" }, key, C.worm(prog, x.progress.unit)), note("A dot marks each over with a wicket.")),
        odds && section(`Win chance: ${c.team}`, null, h("div", { class: "panel" }, C.lines(odds, () => c.team), asTable([["After", (r) => r[0], "l"], [c.team, (r) => r[1] + "%"], [c.other, (r) => 100 - r[1] + "%"]], c.points)), note("An estimate from the score, wickets, balls left and earlier matches here. It was not shown during the match.")),
        section("Runs each over", null, h("div", { class: "cols even", style: { gap: "12px" } }, prog.map((i, n) => h("div", { class: "panel", style: { margin: 0 } }, h("h3", null, i.team), C.overBars(i, n + 1, high)))), note("Dots above a bar are wickets in that over.")),
        parts.length > 0 && section("Parts of the innings", null, h("div", { class: "panel" }, C.legend(prog.map((i, n) => [i.team, n + 1])), h("div", { class: "versus" }, parts.map((k) => HQ.vs(`${PHASE[k]}: runs an over`, x.phases.first[k].rr, x.phases.second[k].rr, 1, "econ"))))),
        asTable([["Over", (r) => r + 1], ...prog.map((i) => [i.short, (r) => i.overs[r] ? `${i.overs[r].t}/${i.overs[r].wt} (${i.overs[r].r})` : DASH])], Array.from({ length: Math.max(...prog.map((i) => i.overs.length)) }, (_, n) => n))];
    }
    if (view === "stands" && some) return [top, ids, bar, h("div", { class: "cols even" }, prog.map((i) => section(i.team, null, h("div", { class: "panel" }, stands(i)))))];
    return [top, ids, bar, x.innings.length ? h("div", { class: "cols even" }, x.innings.map((i) => innings(i, some ? prog.find((q) => q.number === i.number) : null))) : empty("No scorecard for this match", "Only the result was saved."), x.summary_only && note("Only a summary was saved for this match, so some players may be missing."), foot];
  };
  function innings(i, prog) {
    const name = (r) => r.key ? link(T("p/" + r.key), null, r.name) : r.name;
    return h("section", { class: "block" }, h("div", { class: "block-head" }, h("h2", null, i.team), h("h2", null, `${show(i.runs)}/${show(i.wickets)}`, i.overs && h("small", { class: "muted", style: { font: "400 14px var(--body)" } }, ` (${i.overs})`))),
      i.batting.length > 0 && grid([["Batting", (r) => h("span", null, name(r), h("small", { class: "muted", style: { display: "block", "font-weight": 400, "white-space": "normal", "max-width": "46vw" } }, r.out ? r.how_out || "out" : "not out"))], ["R", (r) => h("b", null, show(r.runs), r.out ? "" : "*")], ["B", (r) => show(r.balls)], ["4s", (r) => show(r.fours)], ["6s", (r) => show(r.sixes)], ["SR", (r) => show(r.sr, "sr")]], i.batting),
      i.bowling.length > 0 && h("div", { style: { "margin-top": "10px" } }, grid([["Bowling", name], ["O", (r) => show(r.overs)], ["M", (r) => show(r.maidens)], ["R", (r) => show(r.runs)], ["W", (r) => h("b", null, show(r.wickets))], ["Econ", (r) => show(r.econ, "econ")]], i.bowling)),
      prog && prog.falls.length > 0 && h("p", { class: "note" }, h("b", null, "Fall of wickets "), prog.falls.map((f) => `${f.r}-${f.n} (${f.who}, ${f.o})`).join(", ")));
  }
  function stands(i) {
    const top = Math.max(...i.stands.map((q) => q.r), 1);
    return [C.legend([["First named", 1], ["Second named", 3]]), i.stands.map((q) => { const parts = q.names.map((n) => (q.parts || {})[n] || 0), rest = Math.max(0, q.r - parts.reduce((a, b) => a + b, 0));
      return h("div", { class: "stand" }, h("span", { class: "muted" }, HQ.ordinal(q.wicket)), h("span", null, q.names.map((n, k) => `${n} ${parts[k]}`).join(", "), rest ? `, extras ${rest}` : ""), h("b", null, q.r, q.no ? "*" : "", h("small", { class: "muted" }, ` (${q.b})`)), h("div", { class: "track" }, parts.map((v) => h("i", { style: { width: (v / top) * 100 + "%", "min-width": 0 } })))); })];
  }
  function liveCards(m) {
    const balls = (m.commentary || []).slice().reverse();
    return h("div", { class: "cols even" }, h("div", null, m.batting.length > 0 && section("Batting", null, grid([["Batter", (r) => h("span", null, r.name, r.out ? h("small", { class: "muted" }, " out") : "")], ["R", (r) => h("b", null, r.runs, r.out ? "" : "*")], ["B", (r) => r.balls], ["4s", (r) => r.fours], ["6s", (r) => r.sixes]], m.batting)), m.bowling.length > 0 && section("Bowling", null, grid([["Bowler", (r) => r.name], ["O", (r) => HQ.overs(r.balls, m.balls_per_over)], ["R", (r) => r.runs], ["W", (r) => h("b", null, r.wickets)]], m.bowling))),
      h("div", null, balls.length > 0 && section("Last balls", null, h("div", { class: "list" }, balls.map((b) => h("div", { class: "row" }, h("b", { class: "muted", style: { width: "38px" } }, b.over), h("span", { style: { flex: 1 } }, b.text), h("b", null, b.is_wicket ? "W" : b.runs || "·")))))));
  }
  HQ.liveCards = liveCards;
})();
