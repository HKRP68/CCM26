/* Stats HQ: rivalry matches, and whom to watch out for, from every season of the league. */
(function () {
  "use strict";
  const { h, get, link, T, crest, avatar, section, more, empty, note, plural, when, pages } = HQ;
  const api = (what) => `/api/t/${HQ.tid}/${what}`, team = (id) => HQ.teams[id] || { id, name: "Team", short: "" };
  const half = (t, won) => h("div", { class: "half", style: { "--c": t.colour || "#0f2a6b" } }, crest(t, "l"), h("b", null, t.name), won != null && h("b", { class: "won" }, won));
  const head = (v) => h("div", { class: "duel" }, half(team(v.a), v.met ? v.won[v.a] : null), h("span", { class: "mid" }, "V"), half(team(v.b), v.met ? v.won[v.b] : null));
  const last = (v) => v.form && v.form.length > 0 && h("span", { class: "form", "aria-label": "Winners of the last matches, the newest last" }, v.form.slice().reverse().map((id) => { const t = id && team(id); return h("i", { class: "by", style: { "--c": t ? t.colour || "#0f2a6b" : "transparent" }, title: t ? t.name : "No winner" }, t ? (t.short || t.name).slice(0, 3) : "–"); }));

  /* Players of both teams, and the batters and bowlers who met most. The match page has them too. */
  HQ.watch = (v) => {
    const rows = (id, foe) => (v.watch[id] || []).map((p) => { const body = [avatar({ name: p.name, pid: p.pid, tid: id, face: p.pid }), h("span", { class: "who" }, h("b", null, p.name), h("small", null, [{ user: `v ${v.owners[foe] || team(foe).name}`, team: `v ${team(foe).name}` }[p.against] || "in all matches", ...p.more].join(" · "))), h("span", { class: "said" }, p.line)]; return h("div", { class: "row watch" }, body); });
    const lists = [[v.a, v.b], [v.b, v.a]].map(([id, foe]) => [id, rows(id, foe)]).filter((x) => x[1].length);
    return [lists.length > 0 && section("Players to watch", null, h("div", { class: "cols even" }, lists.map(([id, list]) => h("div", null, h("h3", { class: "watch-team" }, crest(team(id), "s"), team(id).name), h("div", { class: "list" }, list)))), note("First what a player did against the owner of the other team, in every season and for any team. Matches the bot simulated don't count.")),
      v.battles.length > 0 && section("Key battles", null, h("div", { class: "list" }, v.battles.map((d) => h("div", { class: "row" }, h("span", { class: "who" }, h("b", null, `${d.bat} v ${d.bowl}`), h("small", null, d.line))))))].filter(Boolean);
  };

  pages.rivals = async (route) => {
    const [a, b] = route.args;
    if (a && b) {
      const v = await get(api(`rivals/${a}/${b}`));
      return [head(v), h("p", { class: "ribbon" + (v.hot ? " hot" : "") }, v.hot ? "🔥 Rivals: " : "", v.lead), v.met > 0 && h("p", { class: "note" }, [plural(v.met, "match", "matches"), v.close && plural(v.close, "close finish", "close finishes"), v.playoffs && `${v.playoffs} in the playoffs`, v.run > 1 && `${team(v.runner).name} won the last ${v.run}`].filter(Boolean).join(" · ")),
        ...HQ.watch(v),
        v.games.length > 0 && section("Their matches", null, h("div", { class: "list" }, v.games.map((g) => { const body = h("span", { class: "who" }, h("b", null, g.result || "Completed"), h("small", null, [`${team(v.a).short || team(v.a).name} ${g.score[v.a] || HQ.DASH}, ${team(v.b).short || team(v.b).name} ${g.score[v.b] || HQ.DASH}`, g.season, g.date && when(g.date)].filter(Boolean).join(" · "))); return g.t && g.id ? link(`/t/${g.t}/m/${g.id}`, { class: "row" }, body) : h("div", { class: "row" }, body); })))];
    }
    const d = await get(api("rivals"));
    if (!d.rivals.length) return empty("No rivals yet", "The bot finds them before the first match, from all seasons of the league.", link(T("matches"), { class: "btn" }, "All matches"));
    return [h("h2", { class: "day" }, "Rivalry matches"), note("Bigger crowd for the home team, and extra fans for the winner."),
      h("div", { class: "rivals" }, d.rivals.map((v) => h("div", { class: "rival" }, link(T(`rivals/${v.a}/${v.b}`), null, head(v), h("p", null, h("b", null, v.lead), last(v))),
        v.left.length > 0 && h("p", { class: "left" }, v.left.map((f) => link(T("m/" + f.id), { class: "chip" }, `Match ${f.no}${f.day ? `, Day ${f.day}` : ""}`))))))];
  };
})();
