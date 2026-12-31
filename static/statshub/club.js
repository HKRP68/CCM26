/* Stats HQ: the club you run, and every team's dressing room. */
(function () {
  "use strict";
  const { h, icon, get, link, T, crest, section, more, empty, note, segments, form, matchRow, grid, plural, ordinal, DASH, pages } = HQ;
  const C = HQ.charts;
  const points = (v) => (v < 0 ? "−" : "+") + Math.abs(v || 0).toFixed(1);

  /* A team page's head: its own colour as ice, a white divider, its name on navy. */
  function coat(team, line, figures, name) {
    return h("div", { class: "hero coat", style: { "--c": team.colour || "#0f2a6b" } },
      h("div", { class: "hero-top" }, h("span", { class: "side" }, crest(team, "l")), h("div", null, h("h1", null, name || team.name), line && h("p", null, line))),
      figures && h("div", { class: "hung" }, figures.map(([v, label]) => h("div", null, h("b", null, v), h("small", null, label)))));
  }
  const need = (stands, t) => stands && stands.need && t.status !== "completed" ? h("p", { class: "ribbon" + (stands.mark === "Q" ? " good" : stands.mark === "E" ? " bad" : "") }, stands.need) : null;

  const meter = (name, value, word, tone) => h("div", { class: "meter" }, h("span", null, name, word && h("small", null, word)), h("b", null, value),
    h("div", { class: "lane " + (tone || ""), "aria-hidden": "true" }, h("i", { style: { width: Math.max(2, Math.min(100, value)) + "%" } })));
  const step = (was, now) => h("span", { class: now > was ? "up" : now < was ? "down" : null }, `${was} → ${now} ${now > was ? "▲" : now < was ? "▼" : "•"}`);

  function captain(r, own) {
    const played = r.path.filter((p) => p.captain).slice(-5).reverse();
    return section("Captain", null, h("div", { class: "panel" }, r.captain
      ? [h("div", { class: "captain" }, h("span", { class: "who" }, h("b", null, r.captain), h("small", null, r.captain_bonus ? `Gives ${r.captain_bonus}` : r.captain_hurt ? "Injured, so no bonus now" : "No bonus in this tournament")), h("span", { class: "val" }, h("b", null, r.cpi), h("small", null, "form")))]
      : h("p", null, h("b", null, "No captain is set. "), own ? "Your players get no captain bonus until you name one." : "The players get no captain bonus until the team's owner names one.")),
      own && h("div", { class: "actions" }, link(T("captain/" + own.id), { class: "btn" + (r.captain && !r.captain_hurt ? " soft" : "") }, r.captain ? "Change captain" : "Name a captain")),
      played.length > 0 && h("div", { style: { "margin-top": "10px" } }, grid([["Match", (p) => h("span", null, p.no ? `Match ${p.no}` : "Match", h("small", { class: "muted", style: { display: "block", "font-weight": 400 } }, p.vs ? "v " + p.vs : ""))], ["Captain", (p) => h("span", null, p.captain.name, h("small", { class: "muted", style: { display: "block" } }, p.captain.line)), "l"], ["Score", (p) => h("b", null, p.captain.score), null, "Out of 100, by role"]], played)));
  }
  /* Everything that is known about one dressing room. */
  /* `own`: the club as its owner has it, or nothing for everyone else. */
  function room(r, own) {
    const last = r.path.slice().reverse();
    const shown = r.path.length > 1 && { title: "Morale and unity", floor: 0, x: ["Start", ...r.path.map((p) => `${p.no ? "Match " + p.no : "Match"}${p.vs ? " v " + p.vs : ""}`)], short: ["", ...r.path.map((p) => p.no || "•")],
      series: [{ name: "Morale", k: 1, values: [r.path[0].morale_was, ...r.path.map((p) => p.morale)] }, { name: "Unity", k: 3, values: [r.path[0].unity_was, ...r.path.map((p) => p.unity)] }] };
    const tile = (label, value) => h("div", { class: "tile" }, h("small", null, label), h("b", { class: /^[a-z ]+$/i.test(value) ? "word" : null }, value));
    const spirit = h("div", { class: "panel" },
      h("div", { class: "meters" }, meter("Morale", r.morale, r.morale_word), meter("Unity", r.unity, r.unity_word, "g"), meter("Captain form", r.cpi, null, "p")),
      r.counts && h("div", { class: "worth" }, h("span", null, "Every player gets ", h("b", null, points(r.spirit))), r.crowd >= 0.05 && h("span", null, "At home the crowd adds ", h("b", null, points(r.crowd)))));
    const club = r.fans != null && h("div", { class: "tiles" }, tile("Fans", r.fans.toLocaleString("en")), r.reputation != null && tile("Reputation", r.reputation), r.tier && tile("Known as", r.tier));
    const review = r.review && h("div", { class: "panel" }, h("div", { class: "captain" }, h("p", { class: "who" }, r.review.text), h("span", { class: "val" }, h("b", null, r.review.score), h("small", null, "of 100"))),
      [["What worked", r.review.best, "up"], ["Work on", r.review.improve, "down"]].map(([title, rows, tone]) => rows && rows.length > 0 && h("div", { class: "told" }, h("h3", { class: tone }, title), h("ul", null, rows.map((p) => h("li", null, h("b", null, p.title), " ", p.detail))))));
    return [h("div", { class: "cols even" },
      h("div", null, section("Team spirit", null, spirit), club && section("Club", null, club)),
      h("div", null, captain(r, own), review && section("Last review", null, review))),
      shown && section("Match by match", null, h("div", { class: "panel" }, C.legend([["Morale", 1], ["Unity", 3]]), C.lines(shown, () => null))),
      last.length > 0 ? section("What moved it", null, h("div", { class: "list" }, last.map(moved))) : note("Morale and unity start at 50 and move after every match.")];
  }
  const moved = (p) => { const body = [form([p.res]), h("b", null, p.vs ? `v ${p.vs}` : p.no ? `Match ${p.no}` : "Match"), h("span", { class: "moves" }, p.fans ? h("span", { class: p.fans > 0 ? "up" : "down" }, `${p.fans > 0 ? "+" : "−"}${Math.abs(p.fans).toLocaleString("en")} fans`) : null),
    h("small", null, "Morale ", step(p.morale_was, p.morale), " · Unity ", step(p.unity_was, p.unity), h("br"), p.why.join(", "))]; return p.match ? link(T("m/" + p.match), { class: "step" }, body) : h("div", { class: "step" }, body); };

  /* Every team side by side: Table → Dressing rooms. */
  function rooms(ov) {
    const mine = new Set((HQ.mine || []).map((m) => m.id));
    return [grid([["Team", (r) => link(T(`team/${r.id}/room`), { class: "cell" }, crest(HQ.teams[r.id], "s"), h("span", null, h("span", { class: "name" }, r.name), h("abbr", { class: "abbr", title: r.name, style: { "text-decoration": "none" } }, (HQ.teams[r.id] || {}).short || r.name)))],
      ["Morale", (r) => h("span", { class: "big" }, r.morale)], ["Unity", (r) => h("span", { class: "big" }, r.unity)], ["Capt.", (r) => r.captain ? r.cpi : DASH, null, "Captain form"], ov.rooms.some((r) => r.fans != null) && ["Fans", (r) => r.fans == null ? DASH : r.fans.toLocaleString("en")], ["Each", (r) => points(r.spirit), null, "What every player gets"]].filter(Boolean),
      ov.rooms.map((r) => Object.assign({ $: mine.has(r.id) ? "mine" : null }, r)), { class: "grid standings" }),
      note("Happy, settled teams play a little better. “Each” is what every player of the team gains or loses in rating points. Tap a team to see what moved it.")];
  }

  /* ── The club you run ──────────────────────────────────────────── */
  function duel(f, own, ov) {
    const other = f.t1.id === own ? f.t2 : f.t1, us = HQ.teams[own], half = (t) => h("div", { class: "half", style: { "--c": t.colour || "#0f2a6b" } }, crest(t, "l"), h("b", null, t.name));
    const row = (id) => (ov.table || []).find((r) => r.team_id === id) || {}, spirit = (id) => (ov.rooms || []).find((r) => r.id === id) || {}, a = row(own), b = row(other.id), x = spirit(own), y = spirit(other.id);
    const where = [f.home === own ? "At home" : f.home && f.home === other.id ? "Away" : null, f.venue, f.pitch && `${f.pitch} pitch`, f.day].filter(Boolean).join(", ");
    return [h("div", { class: "duel" }, half(us), h("span", { class: "mid" }, "V"), half(other)), h("div", { class: "panel" }, h("p", null, h("b", null, f.stage === "league" ? `Match ${f.no}` : f.stage_label), where && ` · ${where}`), f.locked && h("p", { class: "muted" }, icon("lock"), ` ${HQ.opening(f)}`),
      other.id && h("div", { class: "versus", style: { "margin-top": "12px" } }, HQ.vs("Points", a.points, b.points), x.morale != null && HQ.vs("Morale", x.morale, y.morale), x.unity != null && HQ.vs("Unity", x.unity, y.unity)),
      h("div", { class: "actions" }, link(T("m/" + f.id), { class: "btn" }, "Match details"), other.id && link(T("team/" + other.id), { class: "btn soft" }, "Scout them")))];
  }
  function news() {
    const box = h("div", { class: "panel switch" });
    const draw = (state) => box.replaceChildren(h("div", null, h("b", null, state === "off" ? "Messages are off" : state === "blocked" ? "Press Start in the bot first" : "Messages are on"), h("p", null, state === "blocked" ? "Telegram lets me write to you only after you press Start in our chat." : "On match days the bot writes to you in the morning whether your team is ready. After each match: result, place, what you need, dressing room and next match.")),
      h("button", { type: "button", class: "btn" + (state === "off" ? "" : " soft"), onclick: async (e) => { const next = state === "off" || state === "blocked" ? "on" : "off"; e.currentTarget.disabled = true; try { HQ.news = await HQ.choose(next); } catch (x) { HQ.toast(x.message); } draw(HQ.news); } }, state === "off" || state === "blocked" ? "Turn on" : "Turn off"));
    draw(HQ.news); return box;
  }
  /* Match Ready: the next matches, a few words on each opponent, and what the team still misses. The bot ticks it. */
  const PLACES = { xi: "xi/", captain: "captain/", ground: "ground/", coaches: "coaches/" }, DO = { fit: "Change", xi: "Set now", bowl: "Change", captain: "Choose", pitch: "Choose", coaches: "Open" };
  const either = (list) => list.length > 1 ? `${list.slice(0, -1).join(", ")} or ${list.at(-1)}` : list.join("");
  function ready(b, id) {
    if (!b) return null;
    const game = (g) => { const s = g.scout || {}, form5 = s.form && s.form.length > 0, pitch = g.pitch || either(s.pitches || []), met = s.against || [];
      return h("li", null, h("b", null, `v ${g.vs}`), h("span", { class: "tag" }, { home: "🏠 Home", away: "✈️ Away" }[g.at] || "Neutral ground"), s.rival && h("span", { class: "tag hot" }, "🔥 Rivals"),
        (form5 || s.man || met.length || s.rival || pitch) && h("small", null, form5 && h("span", { class: "form-line" }, form(s.form.slice().reverse())), s.rival && h("span", null, s.rival), met.length > 0 ? met.map((who) => h("span", null, `Watch out for ${who}`)) : s.man && h("span", null, "Watch out for ", h("b", null, s.man)), pitch && h("span", null, `Pitch: ${pitch}`))); };
    const item = (i) => h("li", { class: i.ok ? "ok" : i.ok === false ? "no" : null }, i.ok == null ? h("span", { class: "dot", "aria-hidden": "true" }) : icon(i.ok ? "check" : "close"),
      h("span", null, i.ok === false && i.words ? [h("b", null, i.name), h("small", null, i.words)] : i.name), i.ok === false && link(T(PLACES[i.go] + id), { class: "btn", "aria-label": `${DO[i.key]}: ${i.name}` }, DO[i.key]));
    const when = b.day ? `Day ${b.day}${b.open ? "" : ", " + HQ.opening({ opens: b.opens }).replace("Opens", "opens")}` : "Next match";
    return h("div", { class: "panel team-set match-ready " + (b.ready ? "ready" : "none") }, h("div", { class: "ready-head" }, h("b", null, b.ready ? "You are Match Ready" : "Match Ready"), h("span", null, b.ready ? icon("check") : `${b.done} of ${b.of}`)),
      h("p", null, when), h("ul", { class: "ready-games" }, b.games.slice(0, 4).map(game)), b.games.length > 4 && h("p", null, `And ${b.games.length - 4} more.`), !b.ready && h("ul", { class: "ticks ready-items" }, b.items.map(item)));
  }
  /* Pages of the club with nothing to decide now: one line of buttons, no panels. */
  function shortcuts(me, room) {
    if (!me) return null;
    const ground = me.ground && me.ground.state !== "draft" && !HQ.ground.reminder(me), to = [me.sheet && !HQ.sheet.reminder(me) && ["xi/", "Playing XI: bat first, bowl first"], me.captain && !room && !HQ.captain.reminder(me, room) && ["captain/", "Captain"], me.shirts && ["shirts/", "Shirts and pictures"],
      me.coaches && !HQ.coaches.reminder(me) && ["coaches/", "Coaches and money"], ground && ["ground/", { job: "Home ground: 1 job", match: "Home ground: choose pitch" }[me.ground.state] || "Home ground"]].filter(Boolean);
    return to.length > 0 && h("div", { class: "actions shortcuts" }, to.map(([page, words]) => link(T(page + me.id), { class: "btn soft" }, words)));
  }
  pages.club = async (route, ov) => {
    const own = (HQ.mine || []).filter((m) => m.t === ov.tournament.id), id = +route.args[0] || (own[0] || {}).id, me = own.find((m) => m.id === id), names = me && me.captain ? me : null;
    if (!id) return HQ.initData && !HQ.mine ? h("div", { class: "sk tall" }) : empty("No club here yet", "This page is for the owners of a team in this tournament. The tournament's admin sets who owns which team.", link(T("table"), { class: "btn" }, "See every team"));
    const [x, prep] = await Promise.all([get(`/api/t/${HQ.tid}/team/${id}`), me && HQ.initData ? HQ.private(`/api/me/ready/${me.t}/${id}`).then((r) => r.ready, () => null) : null]);
    const t = x.team, st = x.stands, mine = own.some((m) => m.id === id), row = ov.table.find((r) => r.team_id === id);
    const next = HQ.toPlay(ov.fixtures, id), hurt = ov.injuries.filter((i) => i.team === t.name);
    const heads = [[st.place ? ordinal(st.place) : DASH, st.group || "place"], [st.points, "points"], [`${x.record.w}-${x.record.l}`, "won, lost"], [st.left, "to play"]];
    const warm = (ov.warmups || []).filter((f) => f.status !== "completed" && (f.team1.id === id || f.team2.id === id));
    return [own.length > 1 && h("div", { class: "strip" }, own.map((m) => link(T("club/" + m.id), { class: "chip" + (m.id === id ? " on" : "") }, m.name))),
      ready(prep, id), !prep && HQ.sheet.reminder(me), !prep && HQ.captain.reminder(me, x.room), !(prep && me.ground && me.ground.state === "types") && HQ.ground.reminder(me),
      !(prep && me.coaches && ["unpaid", "hire", "sponsor"].includes(me.coaches.state)) && HQ.coaches.reminder(me),
      coat(t, row && row.form.length ? h("span", { class: "form-line", style: { margin: 0 } }, form(row.form)) : null, heads), need(st, ov.tournament), shortcuts(me, x.room),
      warm.length > 0 && section("Warm-up", null, h("div", { class: "list" }, warm.map((f) => matchRow(f))), note("To play it, reply to the other owner in the group with the tournament command and the word warmup. It counts for nothing.")),
      next.length > 0 && section("Next match", next.length > 1 && more(T(`team/${id}/results`), `${next.length} to play`), duel(next[0], id, ov)),
      hurt.length > 0 && section("Injured", null, h("div", { class: "list" }, hurt.map((i) => h("div", { class: "row" }, h("span", { class: "who" }, h("b", null, i.player_name), h("small", null, i.injury_type)), h("span", null, plural(i.matches_remaining, "match", "matches")))))),
      x.room ? room(x.room, names) : note("Morale, unity and fans are not used in this tournament."),
      !mine && HQ.coaches.show(x.staff), !mine && HQ.ground.show(x.ground),
      x.results.length > 0 && section("Results", more(T(`team/${id}/results`), "All results"), h("div", { class: "list" }, x.results.slice(0, 3).map((f) => matchRow(f)))),
      mine && HQ.news && section("Messages from the bot", null, news()),
      h("div", { class: "actions" }, link(T("team/" + id), { class: "btn soft" }, "Team figures"), link(T(`stats/whatif/${id}`), { class: "btn soft" }, "What happens when…"))];
  };
  HQ.club = { coat, need, room, rooms, shortcuts, ready };
})();
