/* Stats HQ: what every coach has done. */
(function () {
  "use strict";
  const { h, get, link, T, crest, section, empty, note, grid, choice, form, plural, pages, DASH } = HQ;
  const { money, face, stars } = HQ.coaches;
  const api = (what) => `/api/t/${HQ.tid}/${what}`;
  const pct = (v) => v == null ? DASH : v + "%", record = (r) => `${r.w}-${r.l}${r.t ? `-${r.t}` : ""}`;
  const team = (id) => HQ.teams[id] || { name: "A club", short: "" };
  const who = (r, under) => { const body = [face(r.kind), h("span", null, r.name, h("small", null, under))]; return r.id ? link(T("coachstats/" + r.id), { class: "cell" }, body) : h("span", { class: "cell" }, body); };
  const RECORD = [["Mat", (r) => r.m], ["Won", (r) => h("b", null, r.w)], ["Lost", (r) => r.l], ["Win %", (r) => h("b", null, pct(r.pct))]];

  function league(d) {
    const box = h("div"), mine = new Set((HQ.mine || []).map((m) => m.id));
    let kind = "head", every = false;
    const draw = () => {
      const from = (every ? d.ever : d.coaches).filter((r) => !kind || r.kind === kind), own = kind && !every;
      const rows = own ? from.slice().sort((a, b) => ((b.did ? b.did.sort : -1) - (a.did ? a.did.sort : -1)) || b.w - a.w) : from, best = rows.find((r) => r.did && r.did.sort > 0);
      box.replaceChildren(...[
        d.ever && choice([["", "This season"], ["all", "All seasons"]], every ? "all" : "", (v) => { every = v === "all"; draw(); }, "Which seasons"),
        h("div", { style: { margin: (d.ever ? "10px" : "0") + " 0 16px" } }, choice([...d.kinds.map((k) => [k.key, k.name.replace(" Coach", "")]), ["", "All"]], kind, (v) => { kind = v; draw(); }, "Kind of coach")),
        own && best && h("p", { class: "ribbon good" }, `${best.name}: ${best.did.line}`),
        rows.length ? grid([["Coach", (r) => who(r, every ? `${r.about} · ${plural(r.seasons, "season")}` : r.team ? team(r.team).short || team(r.team).name : "no club now")], own && kind !== "head" && [(rows.find((r) => r.did) || { did: {} }).did.unit || "Work", (r) => r.did ? h("b", null, r.did.value) : DASH], ...RECORD, !every && (!own || kind === "head") && ["Last five", (r) => form(r.form), "l"], every && ["Titles", (r) => r.titles || DASH],
        ].filter(Boolean), rows.map((r) => Object.assign({ $: !every && mine.has(r.team) ? "mine" : null }, r)), { class: "grid standings" }) : empty("Nobody yet", "Coaches appear here when a club has signed them."),
        note(every ? "The same coach over every season of this league." : "A match counts for a coach who was in the club's staff when it was played. Tap a coach for the whole story."),
      ].filter(Boolean));
    };
    draw();
    return box;
  }
  HQ.coachStats = async () => {
    const d = await get(api("coachstats"));
    return d.coaches.length || d.ever ? league(d) : empty("No coach has a club yet", "Their figures start with the first signing.", link(T("coaches"), { class: "btn" }, "Clubs and coaches"));
  };

  pages.coachstats = async (route) => {
    if (!route.args[0]) { HQ.go(T("stats/coaches"), { replace: true }); return h("div"); }
    const c = await get(api("coachstats/" + route.args[0])), now = c.team && team(c.team), played = c.m > 0;
    const tile = (label, value) => h("div", { class: "tile" }, h("small", null, label), h("b", { class: /^[a-z ]+$/i.test(value) ? "word" : null }, value));
    const with_ = c.spells.find((s) => s.without && s.m);
    return [HQ.club.coat(now || { name: c.name }, [c.about, now ? now.name : c.spells.length ? "no club now" : "not signed yet"].join(", "),
        [[c.m, c.m === 1 ? "match" : "matches"], [record(c), c.t ? "won, lost, tied" : "won, lost"], [pct(c.pct), "wins"], [c.stars, c.stars === 1 ? "star" : "stars"]], c.name),
      played && h("div", { class: "form-line" }, form(c.form)),
      !played && h("div", { class: "panel" }, c.spells.length ? "No match with a club yet." : "No club has signed this coach."),
      played && h("div", { class: "cols even" },
        h("div", null, section("The work", null, h("div", { class: "panel" }, c.did ? h("p", null, h("b", null, c.did.line + ".")) : h("p", null, "No figures for this department yet."), with_ && h("p", { style: { "margin-top": "8px" } }, `${team(with_.team).name} won ${with_.w} of ${with_.m} with this coach and ${with_.without.w} of ${with_.without.m} without.`)))),
        h("div", null, section("Results", null, h("div", { class: "tiles" }, tile("At home", c.home_m ? `${c.home_w} of ${c.home_m}` : DASH), tile("Playoff wins", c.playoff_w), tile("Titles", c.titles))))),
      (c.price > 0 || c.fees > 0) && section("The cost", null, h("div", { class: "tiles" }, tile("Signed for", money(c.price)), tile("Fees so far", money(c.fees)), tile("Each win cost", c.a_win == null ? DASH : money(c.a_win)))),
      c.spells.length > 0 && (c.spells.length > 1 || c.spells[0].left) && section("Clubs", null, grid([["Club", (r) => link(T("team/" + r.team), { class: "cell" }, crest(team(r.team), "s"), h("span", null, h("span", { class: "name" }, team(r.team).name), h("small", null, r.left || "there now")))], ...RECORD], c.spells)),
      c.seasons.length > 1 && section("Every season", null, grid([["Season", (r) => link(`/t/${r.tid}/coachstats/${r.id}`, { class: "cell" }, h("span", null, h("span", { class: "name" }, r.name), h("small", null, r.clubs.join(", "))))], ...RECORD, ["Titles", (r) => r.titles || DASH]], c.seasons)),
      c.matches.length > 0 && section("Matches", null, h("div", { class: "list" }, c.matches.map((m) => link(T("m/" + m.match), { class: "step" }, form([m.res]), h("b", null, m.vs ? `v ${m.vs}` : "Match"), h("span", { class: "moves" }, m.home ? "home" : ""), h("small", null, [m.no && `Match ${m.no}`, c.spells.length > 1 && team(m.team).name, m.result].filter(Boolean).join(" · ")))))),
      h("div", { class: "actions" }, link(T("stats/coaches"), { class: "btn soft" }, "All coaches"), now && link(T("team/" + c.team), { class: "btn soft" }, now.name))];
  };
})();
